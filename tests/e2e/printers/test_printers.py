import json
import re
import shutil
from collections import Counter
from pathlib import Path
import pytest

from crytic_compile import CryticCompile
from eth_utils.crypto import keccak
from crytic_compile.platform.solc_standard_json import SolcStandardJson

from slither import Slither
from slither.printers.abstract_printer import AbstractPrinter
from slither.printers.summary.declaration import Declaration
from slither.printers.summary.contract import ContractSummary
from slither.printers.summary.require_calls import RequireOrAssert
from slither.printers.summary.constructor_calls import ConstructorPrinter
from slither.printers.summary.variable_order import VariableOrder
from slither.printers.summary.when_not_paused import PrinterWhenNotPaused
from slither.printers.summary.modifier_calls import Modifiers
from slither.printers.summary.function_ids import FunctionIds
from slither.printers.call.call_graph import PrinterCallGraph
from slither.printers.functions.cfg import CFG
from slither.printers.functions.pdg import PDG
from slither.printers.guidance.echidna import Echidna
from slither.printers.inheritance.inheritance import PrinterInheritance
from slither.printers.inheritance.inheritance_graph import PrinterInheritanceGraph
from slither.printers.inheritance.c3_linearization import PrinterC3Linearization
from slither.printers.summary.cheatcodes import CheatcodePrinter
from slither.printers.summary.slithir import PrinterSlithIR
from slither.printers.summary.slithir_ssa import PrinterSlithIRSSA


TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data"

foundry_available = shutil.which("forge") is not None
project_ready = Path(TEST_DATA_DIR, "test_printer_cheatcode/lib/forge-std").exists()


def test_inheritance_graph_printer(solc_binary_path) -> None:
    solc_path = solc_binary_path("0.8.0")
    standard_json = SolcStandardJson()
    standard_json.add_source_file(Path(TEST_DATA_DIR, "test_contract_names", "A.sol").as_posix())
    standard_json.add_source_file(Path(TEST_DATA_DIR, "test_contract_names", "B.sol").as_posix())
    standard_json.add_source_file(Path(TEST_DATA_DIR, "test_contract_names", "B2.sol").as_posix())
    standard_json.add_source_file(Path(TEST_DATA_DIR, "test_contract_names", "C.sol").as_posix())
    compilation = CryticCompile(standard_json, solc=solc_path)
    slither = Slither(compilation)
    # Use register_printer to properly handle multiple compilation units
    slither.register_printer(PrinterInheritanceGraph)
    assert len(slither._printers) > 0
    printer = slither._printers[0]

    output = printer.output("test_printer.dot")
    content = output.elements[0]["name"]["content"]

    pattern = re.compile(r"(?:c\d+_)?(\w+ -> )(?:c\d+_)(\w+)")
    matches = re.findall(pattern, content)
    relations = ["".join(m) for m in matches]

    counter = Counter(relations)

    assert counter["B -> A"] == 2
    assert counter["C -> A"] == 1
    # Let also test the include/exclude interface behavior
    # Check that the interface is not included
    assert "MyInterfaceX" not in content

    slither.include_interfaces = True
    output = printer.output("test_printer.dot")
    content = output.elements[0]["name"]["content"]
    assert "MyInterfaceX" in content

    # Remove test generated files
    Path("test_printer.dot").unlink(missing_ok=True)


@pytest.mark.skipif(
    not foundry_available or not project_ready,
    reason="requires Foundry and project setup",
)
def test_printer_cheatcode():
    slither = Slither(
        Path(TEST_DATA_DIR, "test_printer_cheatcode").as_posix(),
        foundry_compile_all=True,
    )

    slither.register_printer(CheatcodePrinter)
    assert len(slither._printers) > 0
    printer = slither._printers[0]
    output = printer.output("")

    assert (
        output.data["description"]
        == "CounterTest (test/Counter.t.sol)\n\tsetUp\n\t\tdeal - (test/Counter.t.sol#21 (9 - 32)\n\t\tvm.deal(alice,1000000000000000000)\n\n\t\tdeal - (test/Counter.t.sol#22 (9 - 30)\n\t\tvm.deal(bob,2000000000000000000)\n\n\ttestIncrement\n\t\tprank - (test/Counter.t.sol#28 (9 - 24)\n\t\tvm.prank(alice)\n\n\t\tassertEq - (test/Counter.t.sol#30 (9 - 38)\n\t\tassertEq(counter.number(),1)\n\n\t\tprank - (test/Counter.t.sol#32 (9 - 22)\n\t\tvm.prank(bob)\n\n\t\tassertEq - (test/Counter.t.sol#34 (9 - 38)\n\t\tassertEq(counter.number(),2)\n\n"
    )


def test_slithir_printer(solc_binary_path) -> None:
    solc_path = solc_binary_path("0.8.0")
    standard_json = SolcStandardJson()
    standard_json.add_source_file(
        Path(TEST_DATA_DIR, "test_printer_slithir", "bug-2266.sol").as_posix()
    )
    compilation = CryticCompile(standard_json, solc=solc_path)
    slither = Slither(compilation)

    slither.register_printer(PrinterSlithIR)
    assert len(slither._printers) > 0
    printer = slither._printers[0]
    output = printer.output("test_printer_slithir.dot")

    assert "slither.core.solidity_types" not in output.data["description"]


def test_inheritance_text_printer(solc_binary_path) -> None:
    """Test PrinterInheritance text output and JSON structure."""
    solc_path = solc_binary_path("0.8.0")
    standard_json = SolcStandardJson()
    standard_json.add_source_file(Path(TEST_DATA_DIR, "test_contract_names", "A.sol").as_posix())
    standard_json.add_source_file(Path(TEST_DATA_DIR, "test_contract_names", "B.sol").as_posix())
    standard_json.add_source_file(Path(TEST_DATA_DIR, "test_contract_names", "B2.sol").as_posix())
    standard_json.add_source_file(Path(TEST_DATA_DIR, "test_contract_names", "C.sol").as_posix())
    compilation = CryticCompile(standard_json, solc=solc_path)
    slither = Slither(compilation)

    slither.register_printer(PrinterInheritance)
    assert len(slither._printers) > 0
    printer = slither._printers[0]
    output = printer.output("test_inheritance.txt")

    # Data is nested under additional_fields
    data = output.data["additional_fields"]

    # Verify JSON structure has expected keys
    assert "child_to_base" in data
    assert "base_to_child" in data
    assert "paths" in data

    # Verify inheritance relationships: C inherits from A
    assert "C" in data["child_to_base"]
    assert "A" in data["child_to_base"]["C"]["immediate"]

    # Verify reverse relationship: A is base of C
    assert "A" in data["base_to_child"]
    assert "C" in data["base_to_child"]["A"]["immediate"]

    # Verify not_immediate lists are properly populated
    # not_immediate should only contain indirect inheritance (not direct children)
    for contract_name in data["base_to_child"]:
        not_immediate = data["base_to_child"][contract_name]["not_immediate"]
        immediate = data["base_to_child"][contract_name]["immediate"]
        # not_immediate should not contain any contracts that are also in immediate
        assert not set(not_immediate) & set(immediate)


def test_callgraph_printer_toplevel(solc_binary_path) -> None:
    """Test that call-graph printer handles top-level functions without crashing (issue #1437)."""
    solc_path = solc_binary_path("0.8.0")
    standard_json = SolcStandardJson()
    standard_json.add_source_file(
        Path(TEST_DATA_DIR, "test_callgraph_toplevel", "toplevel.sol").as_posix()
    )
    compilation = CryticCompile(standard_json, solc=solc_path)
    slither = Slither(compilation)

    slither.register_printer(PrinterCallGraph)
    assert len(slither._printers) > 0
    printer = slither._printers[0]
    output = printer.output("test_callgraph_toplevel")
    content = output.elements[0]["name"]["content"]

    # Check that top-level functions are rendered in their own cluster
    assert "cluster_toplevel" in content
    assert 'label = "[Top Level]"' in content

    # Check that top-level functions are present as nodes (with full signatures)
    assert "toplevel_add(uint256,uint256)" in content
    assert "toplevel_multiply(uint256,uint256)" in content
    assert "toplevel_calculate(uint256,uint256)" in content

    # Check that calls between top-level functions are rendered
    # calculate calls add and multiply
    assert '"toplevel_calculate(uint256,uint256)" -> "toplevel_add(uint256,uint256)"' in content
    assert (
        '"toplevel_calculate(uint256,uint256)" -> "toplevel_multiply(uint256,uint256)"' in content
    )

    # Check that contract-to-top-level call edges are rendered
    # Calculator.compute calls calculate, Calculator.simpleAdd calls add
    # Node IDs include contract.id which varies, so we check for the pattern
    assert '" -> "toplevel_calculate(uint256,uint256)"' in content  # compute -> calculate
    assert (
        '" -> "toplevel_add(uint256,uint256)"' in content
    )  # simpleAdd -> add (and calculate -> add)

    # Clean up generated files
    Path("test_callgraph_toplevel.all_contracts.call-graph.dot").unlink(missing_ok=True)
    Path("test_callgraph_toplevel.Calculator.call-graph.dot").unlink(missing_ok=True)


def test_c3_linearization_printer(solc_binary_path) -> None:
    """Test the C3 linearization printer with a diamond inheritance pattern."""
    solc_path = solc_binary_path("0.8.0")
    standard_json = SolcStandardJson()
    standard_json.add_source_file(
        Path(TEST_DATA_DIR, "test_c3_linearization", "diamond.sol").as_posix()
    )
    compilation = CryticCompile(standard_json, solc=solc_path)
    slither = Slither(compilation)

    slither.register_printer(PrinterC3Linearization)
    assert len(slither._printers) > 0
    printer = slither._printers[0]
    output = printer.output("")

    # Check that all contracts are present in the output
    assert "C3 Linearization for D" in output.data["description"]
    assert "C3 Linearization for C" in output.data["description"]
    assert "C3 Linearization for B" in output.data["description"]
    assert "C3 Linearization for A" in output.data["description"]

    # Check JSON output structure for contract D (diamond inheritance)
    linearizations = output.data["additional_fields"]["linearizations"]
    assert "D" in linearizations

    # D's linearization should be [D, C, B, A] per C3 algorithm
    d_order = [entry["contract"] for entry in linearizations["D"]["order"]]
    assert d_order == ["D", "C", "B", "A"]

    # Check constructor order is reverse of linearization
    d_constructors = linearizations["D"]["constructor_order"]
    assert d_constructors == ["A", "B", "C", "D"]

    # A contract without a constructor of its own does not have one
    e_order = linearizations["E"]["order"]
    assert [entry["has_constructor"] for entry in e_order] == [False, True, True]
    assert linearizations["E"]["constructor_order"] == ["A", "B"]


def test_slithir_ssa_printer_top_level_functions(solc_binary_path) -> None:
    solc_path = solc_binary_path("0.8.0")
    standard_json = SolcStandardJson()
    standard_json.add_source_file(
        Path(TEST_DATA_DIR, "test_printer_slithir_ssa", "free_function.sol").as_posix()
    )
    compilation = CryticCompile(standard_json, solc=solc_path)
    slither = Slither(compilation)

    slither.register_printer(PrinterSlithIRSSA)
    printer = slither._printers[0]
    output = printer.output("")

    description = output.data["description"]
    assert "slithir.func internal @square(%val: uint256)" in description
    # The parameter of square receives the argument of its caller
    assert (
        '^bb0(%val#0: uint256) entry_point {entry_args = [[%"A.f(uint256)::x"#0]]}:' in description
    )
    assert "slithir.mul %val#0, %val#0" in description


def test_cfg_printer_free_functions(solc_binary_path, tmp_path, monkeypatch) -> None:
    """crytic/slither#1199: the cfg printer wrote no dot file for free functions"""
    solc_path = solc_binary_path("0.8.0")
    slither = Slither(
        Path(TEST_DATA_DIR, "test_printer_slithir_ssa", "free_function.sol").as_posix(),
        solc=solc_path,
    )
    monkeypatch.chdir(tmp_path)
    slither.register_printer(CFG)
    output = slither._printers[0].output("")

    assert sorted(p.name for p in tmp_path.iterdir()) == ["A-f(uint256).dot", "square(uint256).dot"]
    assert "val * val" in Path(tmp_path, "square(uint256).dot").read_text()
    assert "Export square(uint256).dot" in output.data["description"]


def test_echidna_printer_receive_fallback(solc_binary_path) -> None:
    """crytic/slither#1331: receive and fallback were both named "()" """
    solc_path = solc_binary_path("0.8.0")
    slither = Slither(
        Path(TEST_DATA_DIR, "test_printer_echidna", "receive_fallback.sol").as_posix(),
        solc=solc_path,
    )
    slither.register_printer(Echidna)
    output = slither._printers[0].output("")

    payable = json.loads(output.data["description"])["payable"]
    assert sorted(payable["ReceiveFallback"]) == ["deposit()", "fallback()", "receive()"]


def test_echidna_printer_new_contract_not_constant(solc_binary_path) -> None:
    """Contract creation makes a function non-constant (the check used the Expression class)"""
    solc_path = solc_binary_path("0.8.0")
    slither = Slither(
        Path(TEST_DATA_DIR, "test_printer_echidna", "new_contract.sol").as_posix(),
        solc=solc_path,
    )
    slither.register_printer(Echidna)
    output = slither._printers[0].output("")

    constant = json.loads(output.data["description"])["constant_functions"]
    assert constant["Creator"] == ["noop()"]


def test_pdg_printer(solc_binary_path, tmp_path, monkeypatch) -> None:
    """Data dependence from the def-use index (through the merge of y), control dependence
    from post-dominance: only the assignment inside the if depends on the condition."""
    solc_path = solc_binary_path("0.8.0")
    slither = Slither(Path(TEST_DATA_DIR, "test_printer_pdg", "pdg.sol").as_posix(), solc=solc_path)
    monkeypatch.chdir(tmp_path)
    slither.register_printer(PDG)
    output = slither._printers[0].output("")

    assert "Export C-f(uint256,bool).pdg.dot" in output.data["description"]
    dot = Path(tmp_path, "C-f(uint256,bool).pdg.dot").read_text()
    assert dot.startswith("digraph{")
    [graph] = output.data["additional_fields"]["graphs"]
    assert graph["function"] == "C.f(uint256,bool)"
    label = {
        node["id"]: "return" if node["type"] == "RETURN" else node["source"]
        for node in graph["nodes"]
    }
    by_label = {text: node_id for node_id, text in label.items()}
    data = {(label[e["from"]], label[e["to"]], e["variable"]) for e in graph["data"]}
    # total = y and return y read both definitions of y, merged after the if
    assert {edge for edge in data if edge[2] == "y"} == {
        ("y = x", "total = y", "y"),
        ("y = x + 1", "total = y", "y"),
        ("y = x", "return", "y"),
        ("y = x + 1", "return", "y"),
    }
    control = {(label[e["from"]], label[e["to"]]) for e in graph["control"]}
    assert control == {("up", "y = x + 1")}
    assert f"{by_label['up']}->{by_label['y = x + 1']}[style=dashed];" in dot


def test_echidna_printer_internal_library_calls(solc_binary_path) -> None:
    """An internal library function runs in the caller: calling it is not an external call,
    but the external calls it makes are."""
    solc_path = solc_binary_path("0.8.0")
    slither = Slither(
        Path(TEST_DATA_DIR, "test_printer_echidna", "library_calls.sol").as_posix(),
        solc=solc_path,
    )
    slither.register_printer(Echidna)
    output = slither._printers[0].output("")

    external = json.loads(output.data["description"])["have_external_calls"]
    assert sorted(external["LibraryCalls"]) == ["delegated()", "inlinedCall()"]


def test_echidna_printer_storage_parameters(solc_binary_path) -> None:
    """Writes through a storage parameter are attributed to the caller: passing storage to a
    helper that only reads it leaves the caller constant."""
    solc_path = solc_binary_path("0.8.0")
    slither = Slither(
        Path(TEST_DATA_DIR, "test_printer_echidna", "storage_parameters.sol").as_posix(),
        solc=solc_path,
    )
    slither.register_printer(Echidna)
    output = slither._printers[0].output("")

    constant = json.loads(output.data["description"])["constant_functions"]
    assert "peek()" in constant["StorageParameters"]
    assert "bump()" not in constant["StorageParameters"]


# Printers whose output covers their compilation unit only: Slither runs one instance per unit
PER_UNIT_PRINTERS: list[type[AbstractPrinter]] = [
    FunctionIds,
    Modifiers,
    PrinterWhenNotPaused,
    VariableOrder,
    ConstructorPrinter,
    RequireOrAssert,
    ContractSummary,
    Declaration,
    CFG,
    PDG,
    PrinterSlithIR,
    PrinterSlithIRSSA,
]


def _descriptions(slither: Slither, printer: type[AbstractPrinter]) -> str:
    slither.register_printer(printer)
    return "".join(output["description"] for output in slither.run_printers())


@pytest.mark.parametrize("printer", PER_UNIT_PRINTERS, ids=lambda p: p.ARGUMENT)
def test_printer_prints_each_unit_once(printer, solc_binary_path, tmp_path, monkeypatch) -> None:
    """With two compilation units, the instance of each unit printed both units"""
    solc_path = solc_binary_path("0.8.0")
    for name in ("A.sol", "B.sol"):
        shutil.copy(Path(TEST_DATA_DIR, "test_printer_units", name), tmp_path)
    monkeypatch.chdir(tmp_path)
    two_units = CryticCompile("A.sol", solc=solc_path)
    second = CryticCompile("B.sol", solc=solc_path)
    for name, unit in second.compilation_units.items():
        two_units.compilation_units[f"{name}-B"] = unit
    alone = _descriptions(Slither(second), printer)
    together = _descriptions(Slither(two_units), printer)
    assert alone.count("UnitB") > 0
    assert together.count("UnitB") == alone.count("UnitB")


def test_inheritance_graph_single_shown_base(solc_binary_path, tmp_path, monkeypatch) -> None:
    """When interfaces are left out and one base remains, the edge goes to that base"""
    solc_path = solc_binary_path("0.8.0")
    monkeypatch.chdir(tmp_path)
    slither = Slither(
        Path(TEST_DATA_DIR, "test_printer_inheritance_graph", "interface_first.sol").as_posix(),
        solc=solc_path,
    )
    slither.register_printer(PrinterInheritanceGraph)
    output = slither._printers[0].output("test_printer.dot")
    content = output.elements[0]["name"]["content"]

    edges = re.findall(r"c\d+_(\w+) -> c\d+_(\w+)", content)
    assert ("Derived", "Base") in edges
    assert ("Derived", "IThing") not in edges


def test_echidna_printer_constants(solc_binary_path) -> None:
    """State variable initializers (crytic/slither#465), keccak256 of constants (#1512) and the
    values the value-set analysis proves are constants for echidna"""
    solc_path = solc_binary_path("0.8.0")
    slither = Slither(
        Path(TEST_DATA_DIR, "test_printer_echidna", "constants.sol").as_posix(),
        solc=solc_path,
    )
    slither.register_printer(Echidna)
    output = slither._printers[0].output("")

    constants = json.loads(output.data["description"])["constants_used"]["C"]

    def values(function: str) -> set[str]:
        return {c["value"] for group in constants[function] for c in group}

    assert "1" in values("slitherConstructorVariables()")
    slot = "0x" + keccak(b"my.slot").hex()
    assert slot in values("slitherConstructorConstantVariables()")
    assert "my.slot" in values("slitherConstructorConstantVariables()")
    assert "0x" + keccak(b"something").hex() in values("f()")
    # The literal hashed, which the folded hash keeps as its preimage
    assert "something" in values("f()")
    assert "21" in values("g()")
