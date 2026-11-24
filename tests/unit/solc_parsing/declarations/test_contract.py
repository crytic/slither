"""Contracts built from the typed AST, in both AST flavors."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither
from slither.core.declarations import Contract, Function
from slither.slithir.operations import InternalCall


SlitherFromSource = Callable[..., AbstractContextManager[Slither]]


def test_library_before_0_4_12(slither_from_solidity_source: SlitherFromSource) -> None:
    # The legacy AST of solc < 0.4.12 has no contractKind
    source = """
    library L {
        function f() {}
    }
    contract C {}
    """
    with slither_from_solidity_source(source, "0.4.11", legacy=True) as slither:
        library: Contract = slither.get_contract_from_name("L")[0]
        contract: Contract = slither.get_contract_from_name("C")[0]
        assert library.is_library
        assert library.contract_kind == "library"
        assert not contract.is_library


def _base_calls(function: Function) -> list[tuple[str, list[str]]]:
    """(called constructor, arguments) of the base constructor calls of a constructor."""
    calls = []
    for statement in function.explicit_base_constructor_calls_statements:
        for ir in statement.nodes[-1].irs:
            if isinstance(ir, InternalCall) and ir.function is not None:
                calls.append((ir.function.canonical_name, [str(a) for a in ir.arguments]))
    return calls


INHERITANCE_ARGUMENTS = """
contract A {
    uint256 public a;
    constructor(uint256 x) public { a = x; }
}
contract Z {
    constructor(uint256 z) public {}
}
contract B is A(1) {}
contract C is Z(2), A {
    constructor(uint256 y) A(y + 1) public {}
}
contract D is B {}
"""


def test_inheritance_list_arguments_are_base_constructor_calls(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    for version, legacy in (("0.8.19", False), ("0.6.12", True), ("0.5.17", False)):
        source = INHERITANCE_ARGUMENTS
        if version == "0.8.19":
            source = source.replace(" public {", " {")
        with slither_from_solidity_source(source, version, legacy=legacy) as slither:
            b: Contract = slither.get_contract_from_name("B")[0]
            implicit = b.constructors_declared
            assert implicit is not None and implicit.is_implicit_constructor
            assert implicit.parameters == [] and b.constructor is implicit
            assert _base_calls(implicit) == [("A.constructor(uint256)", ["1"])]
            # Most derived base first, as solc evaluates the arguments: A, then Z
            c: Contract = slither.get_contract_from_name("C")[0]
            constructor = c.constructors_declared
            assert constructor is not None and not constructor.is_implicit_constructor
            calls = _base_calls(constructor)
            assert [name for name, _ in calls] == [
                "A.constructor(uint256)",
                "Z.constructor(uint256)",
            ]
            assert calls[1][1] == ["2"]
            # The base constructor calls run before the body, after the entry point
            entry = constructor.entry_point
            assert entry is not None
            first = constructor.explicit_base_constructor_calls_statements[0].nodes[-1]
            assert entry.sons == [first]
            # A derived contract inherits the implicit constructor and its calls
            d: Contract = slither.get_contract_from_name("D")[0]
            inherited = d.constructor
            assert inherited is not None and inherited.is_implicit_constructor
            assert _base_calls(inherited) == [("A.constructor(uint256)", ["1"])]


def test_old_style_constructor_gets_inheritance_list_arguments(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    source = """
    contract A {
        function A(uint256 x) public {}
    }
    contract B is A(7) {
        uint256 b;
        function B() public { b = 1; }
    }
    """
    with slither_from_solidity_source(source, "0.4.24", legacy=True) as slither:
        b: Contract = slither.get_contract_from_name("B")[0]
        constructor = b.constructors_declared
        assert constructor is not None and not constructor.is_implicit_constructor
        assert _base_calls(constructor) == [("A.A(uint256)", ["7"])]
        assert len([f for f in b.functions if f.is_constructor and f.contract_declarer == b]) == 1
