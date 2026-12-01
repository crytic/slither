"""
slither binds every name to the declaration solc references, and resolves the calls of the
using-for issues whose root cause was name resolution.

The binding check walks the expressions of every function analyzed in the contract declaring it
(where virtual dispatch does not apply), modifier invocations included, and compares the
declaration each Identifier denotes with solc's referencedDeclaration, through their source
locations.
"""

import shutil
from typing import Any
from pathlib import Path

import pytest
from crytic_compile import CryticCompile
from crytic_compile.platform.solc_standard_json import SolcStandardJson

from slither import Slither
from slither.core.declarations import Contract, Enum, Function, Structure
from slither.core.expressions.expression import Expression
from slither.core.expressions.identifier import Identifier
from slither.core.solidity_types import UserDefinedType
from slither.core.source_mapping.source_mapping import SourceMapping
from slither.detectors.reentrancy.reentrancy_eth import ReentrancyEth
from slither.core.declarations.import_directive import Import
from slither.slithir.operations import (
    EventCall,
    InternalCall,
    LibraryCall,
    Member,
    NewStructure,
    Operation,
    OperationWithLValue,
    SolidityCall,
)
from slither.visitors.expression.expression import ExpressionVisitor
from tests.unit.solc_parsing.resolution.solc_oracle import split_sources

TEST_DATA = Path(__file__).resolve().parent / "test_data"
ISSUES = TEST_DATA / "issues"

Location = tuple[int, int, str]


class _Identifiers(ExpressionVisitor):
    def __init__(self, expression: Expression) -> None:
        self.found: list[Identifier] = []
        super().__init__(expression)

    def _post_identifier(self, expression: Identifier) -> None:
        self.found.append(expression)


def _location(src: str, files: dict[int, str]) -> Location:
    start, length, index = (int(part) for part in src.split(":"))
    return start, length, files[index]


def _solc_references(crytic_compile: CryticCompile) -> dict[Location, Location]:
    """The location of each solc reference, to the location of the declaration it denotes"""
    nodes: dict[int, str] = {}
    references: list[tuple[str, int]] = []
    files: dict[int, str] = {}
    for unit in crytic_compile.compilation_units.values():
        for source_unit in unit.source_units.values():
            files[int(source_unit.ast["src"].split(":")[2])] = source_unit.filename.absolute
            stack: list[Any] = [source_unit.ast]
            while stack:
                node = stack.pop()
                if isinstance(node, list):
                    stack.extend(node)
                    continue
                if not isinstance(node, dict):
                    continue
                if "id" in node and "src" in node:
                    nodes[node["id"]] = node["src"]
                # IdentifierPath: the name of a modifier invocation, as in `A.m` (solc >= 0.8)
                is_name = node.get("nodeType") in ("Identifier", "IdentifierPath")
                if is_name and node.get("referencedDeclaration"):
                    references.append((node["src"], node["referencedDeclaration"]))
                stack.extend(node.values())
    return {
        _location(src, files): _location(nodes[ref], files)
        for src, ref in references
        if ref in nodes
    }


def _contains(outer: Location, inner: Location) -> bool:
    return (
        outer[2] == inner[2] and outer[0] <= inner[0] and inner[0] + inner[1] <= outer[0] + outer[1]
    )


def _slither_bindings(slither: Slither) -> dict[Location, Location]:
    bindings = {}
    functions: list[Function] = [
        f for c in slither.contracts for f in c.functions_and_modifiers_declared
    ]
    functions += [f for unit in slither.compilation_units for f in unit.functions_top_level]
    for function in functions:
        for node in function.nodes:
            if node.expression is None:
                continue
            for identifier in _Identifiers(node.expression).found:
                declaration = identifier.value.source_mapping
                if declaration is None or identifier.source_mapping is None:
                    continue
                use = identifier.source_mapping
                bindings[(use.start, use.length, use.filename.absolute)] = (
                    declaration.start,
                    declaration.length,
                    declaration.filename.absolute,
                )
    return bindings


def _slither(paths: list[Path], solc: str) -> Slither:
    standard_json = SolcStandardJson()
    for path in paths:
        standard_json.add_source_file(path.as_posix())
    return Slither(CryticCompile(standard_json, solc=solc), disallow_partial=True)


def _write_case(case: Path, directory: Path) -> list[Path]:
    """Write the sources of a case to directory; their paths relative to it"""
    if case.is_dir():
        shutil.copytree(case, directory, dirs_exist_ok=True)
        return sorted(p.relative_to(directory) for p in directory.rglob("*.sol"))
    paths = []
    for name, content in split_sources(case.read_text()).items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        paths.append(Path(name))
    return paths


CASES = sorted((TEST_DATA / "cases").glob("*.sol")) + sorted(ISSUES.iterdir())


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_identifiers_bind_to_solc_declarations(
    case: Path, solc_binary_path, tmp_path, monkeypatch
) -> None:
    # solc only reads the files of its working directory
    monkeypatch.chdir(tmp_path)
    version = "0.8.24" if case.name == "pr3166" else "0.8.33"
    slither = _slither(_write_case(case, tmp_path), solc_binary_path(version))
    assert slither.crytic_compile is not None
    expected = _solc_references(slither.crytic_compile)
    bound = _slither_bindings(slither)
    assert bound
    # slither locates a local variable at its declaration statement, which contains the
    # declaration solc locates
    wrong = {
        use: (bound[use], expected[use])
        for use in bound
        if use in expected and not _contains(bound[use], expected[use])
    }
    assert wrong == {}


def _calls(function: Function, kind: type) -> list:
    return [ir for node in function.nodes for ir in node.irs if isinstance(ir, kind)]


def test_bases_bind_by_id_2757(solc_binary_path) -> None:
    """A base named like a library imported elsewhere is the interface the file imports
    (crytic/slither#2757: the analysis looped forever)"""
    slither = _slither(sorted((ISSUES / "i2757").glob("*.sol")), solc_binary_path("0.8.33"))
    vault = slither.get_contract_from_name("Vault")[0]
    assert [(b.name, b.contract_kind) for b in vault.inheritance] == [("Errors", "interface")]
    function = vault.get_function_from_signature("f(uint256)")
    assert function is not None
    calls = _calls(function, LibraryCall)
    assert [(c.destination.name, c.function.name) for c in calls] == [("Helper", "h")]


def test_alias_does_not_collapse_to_local_name_3163(solc_binary_path) -> None:
    """ErrorsLib.NotOwner is the error of the imported library, not of the local library named
    Errors (crytic/slither#3163: withdraw lost its IR, hiding a reentrancy)"""
    slither = _slither(sorted((ISSUES / "i3163").glob("*.sol")), solc_binary_path("0.8.33"))
    vault = slither.get_contract_from_name("Vault")[0]
    withdraw = vault.get_function_from_signature("withdraw()")
    assert withdraw is not None
    assert [v.name for v in withdraw.state_variables_written] == ["balances"]
    slither.register_detector(ReentrancyEth)
    assert sum(len(results) for results in slither.run_detectors()) == 1


def test_global_using_for_by_declaration_3166(solc_binary_path) -> None:
    """Two files declare the same struct, value type and global using-for: each call uses the
    library attached to its own type (crytic/slither PR #3166)"""
    slither = _slither([ISSUES / "pr3166" / "All.sol"], solc_binary_path("0.8.24"))
    contracts = [c for c in slither.contracts if c.name == "C"]
    assert len(contracts) == 2
    for contract in contracts:
        directory = Path(contract.source_mapping.filename.absolute).parent
        function = contract.get_function_from_signature("f((uint256))")
        assert function is not None
        calls = _calls(function, LibraryCall) + _calls(function, InternalCall)
        libraries = {Path(c.function.source_mapping.filename.absolute).parent for c in calls}
        assert len(calls) == 2
        assert libraries == {directory}


def test_using_for_merges_bases_3082(solc_binary_path) -> None:
    """Inherited bodies use the using-for of the contract declaring them (crytic/slither#3082)"""
    slither = _slither([ISSUES / "i3082" / "D.sol"], solc_binary_path("0.8.33"))
    derived = slither.get_contract_from_name("Derived")[0]
    for signature, library in (("callPing(uint256)", "LibA"), ("callPong(uint256)", "LibB")):
        function = derived.get_function_from_signature(signature)
        assert function is not None
        calls = _calls(function, LibraryCall)
        assert [c.destination.name for c in calls] == [library]
        assert isinstance(calls[0].destination, Contract)


def test_aliased_library_named_like_the_importer_1985(solc_binary_path) -> None:
    """A library calls the same-named library it imports under an alias, not itself
    (crytic/slither#1985: 'Impossible to generate IR', or a call resolved to itself)"""
    paths = sorted((ISSUES / "i1985").rglob("*.sol"))
    slither = _slither(paths, solc_binary_path("0.8.33"))
    libraries = {
        Path(c.source_mapping.filename.absolute).parent.name: c
        for c in slither.get_contract_from_name("Checkpoints")
    }
    wrapper, base = libraries["wrapper"], libraries["base"]
    assert sorted(f.name for f in wrapper.functions) == ["latest", "push"]
    for function in wrapper.functions:
        calls = _calls(function, LibraryCall)
        assert [c.destination for c in calls] == [base], function.name
        assert [c.function.contract for c in calls] == [base], function.name


def _issue(name: str, solc_binary_path) -> Slither:
    return _slither(sorted((ISSUES / name).rglob("*.sol")), solc_binary_path("0.8.33"))


def _function(slither: Slither, contract: str, name: str) -> Function:
    return next(f for f in slither.get_contract_from_name(contract)[0].functions if f.name == name)


def _directory(declaration: SourceMapping) -> str:
    assert declaration.source_mapping is not None
    return Path(declaration.source_mapping.filename.absolute).parent.name


def test_aliased_contract_named_like_the_importer_2954(solc_binary_path) -> None:
    """The struct members are typed with the structs of their own files (crytic/slither#2954:
    'Type not found struct Structs.UserSupplyData')"""
    slither = _issue("i2954", solc_binary_path)
    members = _calls(_function(slither, "FluidDexResolver", "shifts"), Member)
    structures = [
        m.lvalue.type.type
        for m in members
        if isinstance(m.lvalue.type, UserDefinedType) and isinstance(m.lvalue.type.type, Structure)
    ]
    assert [(s.name, _directory(s)) for s in structures] == [
        ("ShiftChanges", "dex"),
        ("UserSupplyData", "liquidity"),
    ]


def test_two_libraries_named_math_2650(solc_binary_path) -> None:
    """crytic/slither#2650: 'Impossible to generate IR for Zaros.g'"""
    slither = _issue("i2650", solc_binary_path)
    calls = _calls(_function(slither, "Zaros", "g"), LibraryCall)
    assert [(c.function.name, _directory(c.function)) for c in calls] == [("abs", "other")]
    convert = _function(slither, "VaultBase", "_convert")
    rounding = convert.parameters[1].type
    assert isinstance(rounding, UserDefinedType) and isinstance(rounding.type, Enum)
    assert _directory(rounding.type) == "oz"


def test_interface_named_like_a_base_library_2562(solc_binary_path) -> None:
    """crytic/slither#2562: the call of the base resolved in the interface named Checkpoints"""
    slither = _issue("i2562", solc_binary_path)
    calls = _calls(_function(slither, "VotesBase", "_len"), LibraryCall)
    assert [(c.function.name, c.destination.contract_kind) for c in calls] == [
        ("length", "library")
    ]


def test_struct_named_like_the_base_struct_2204(solc_binary_path) -> None:
    """crytic/slither#2204: IndexError building the base's struct"""
    slither = _issue("i2204", solc_binary_path)
    derived = slither.get_contract_from_name("Derived")[0]
    built = sorted(
        (len(ir.arguments), Path(ir.structure.source_mapping.filename.absolute).name)
        for function in derived.functions
        for ir in _calls(function, NewStructure)
    )
    assert built == [(1, "Base.sol"), (3, "Derived.sol")]


def test_named_arguments_of_same_named_structs_2217(solc_binary_path) -> None:
    """crytic/slither#2217: AssertionError reordering the named arguments of an Order"""
    slither = _issue("i2217", solc_binary_path)
    built = [
        (_directory(ir.structure), [str(a) for a in ir.arguments])
        for ir in _calls(_function(slither, "Book", "take"), NewStructure)
    ]
    assert built == [("structs", ["a", "msg.sender", "True"]), ("base", ["msg.sender", "a"])]


def _operands(ir: Operation) -> list[object]:
    values: list[object] = list(ir.read)
    if isinstance(ir, OperationWithLValue):
        values.append(ir.lvalue)
    return values


def test_module_aliases_bind_at_resolution(solc_binary_path, tmp_path, monkeypatch) -> None:
    """A name qualified by a module alias (import "f" as M, import * as M), possibly through
    another alias (M.N.X), denotes the declaration of the imported file: no Import reaches the
    IR to be looked up later"""
    monkeypatch.chdir(tmp_path)
    paths = _write_case(TEST_DATA / "cases" / "module_aliases.sol", tmp_path)
    slither = _slither(paths, solc_binary_path("0.8.33"))
    main = slither.get_contract_from_name("Main")[0]
    assert [base.name for base in main.inheritance] == ["Base"]
    origin = main.get_state_variable_from_name("origin")
    assert origin is not None and isinstance(origin.type, UserDefinedType)
    assert isinstance(origin.type.type, Structure)
    assert origin.type.type.source_mapping.filename.short == "inner.sol"
    run = main.get_function_from_signature("run(uint256)")
    assert run is not None
    irs = [ir for node in run.nodes for ir in node.irs]
    assert not [ir for ir in irs for value in _operands(ir) if isinstance(value, Import)]
    assert [(c.destination.name, c.function.name) for c in _calls(run, LibraryCall)] == [
        ("Math", "double"),
        ("Math", "double"),
    ]
    assert [ir.structure.name for ir in _calls(run, NewStructure)] == ["Point"]
    errors = [ir.function.name for ir in _calls(run, SolidityCall) if "revert" in ir.function.name]
    assert errors == ["revert Denied(uint256)"]
    assert [ir.name for ir in _calls(run, EventCall)] == ["Moved"]
    hook = main.get_function_from_signature("hook()")
    assert hook is not None
    assert [str(v) for v in hook.variables_read] == ["LIMIT"]
