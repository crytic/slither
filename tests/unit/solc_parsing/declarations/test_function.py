"""Function bodies built from the typed AST, in both AST flavors."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither
from slither.core.declarations import Contract, Function
from slither.core.expressions import AssignmentOperation, CallExpression, TupleExpression
from slither.slithir.operations import HighLevelCall, Unpack


SlitherFromSource = Callable[..., AbstractContextManager[Slither]]


def _function(slither: Slither, name: str) -> Function:
    contract: Contract = slither.get_contract_from_name("C")[0]
    function = contract.get_function_from_signature(name)
    assert function is not None
    return function


def test_tuple_declaration_with_omitted_component(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    source = """
    contract C {
        function f() public {
            (uint a, , uint c) = (1, 2, 3);
            (, , uint d) = (4, 5, 6);
        }
    }
    """
    with slither_from_solidity_source(source) as slither:
        f = _function(slither, "f()")
        values = {v.name: str(v.expression) for v in f.local_variables}
        assert values == {"a": "1", "c": "3", "d": "6"}


def test_try_returns_with_unnamed_value(slither_from_solidity_source: SlitherFromSource) -> None:
    source = """
    contract C {
        function g() external returns (uint, uint) {
            return (1, 2);
        }
        function f() public {
            try this.g() returns (uint, uint b) {
                b;
            } catch {}
        }
    }
    """
    with slither_from_solidity_source(source) as slither:
        f = _function(slither, "f()")
        unpacks = [ir for node in f.nodes for ir in node.irs if isinstance(ir, Unpack)]
        assert [(str(ir.lvalue), ir.index) for ir in unpacks] == [("b", 1)]
        # The unnamed value keeps its position in the assigned tuple
        assignments = [
            n.expression for n in f.nodes if isinstance(n.expression, AssignmentOperation)
        ]
        assert len(assignments) == 1
        left = assignments[0].expression_left
        assert isinstance(left, TupleExpression)
        assert [str(e) if e else None for e in left.expressions] == [None, "b"]


def _calls(function: Function) -> list[CallExpression]:
    calls = [c for node in function.nodes for c in node.calls_as_expression]
    return [c for c in calls if isinstance(c, CallExpression)]


def test_legacy_named_arguments(slither_from_solidity_source: SlitherFromSource) -> None:
    source = """
    contract C {
        struct S { uint a; uint b; }
        function f() public {
            S memory s = S({b: 2, a: 1});
        }
    }
    """
    for legacy in (False, True):
        with slither_from_solidity_source(source, "0.7.6", legacy=legacy) as slither:
            calls = _calls(_function(slither, "f()"))
            assert [call.names for call in calls] == [["b", "a"]]


def test_legacy_call_options(slither_from_solidity_source: SlitherFromSource) -> None:
    source = """
    contract C {
        function g() external payable {}
        function f() public {
            this.g{value: 1, gas: 2}();
        }
    }
    """
    for legacy in (False, True):
        with slither_from_solidity_source(source, "0.7.6", legacy=legacy) as slither:
            f = _function(slither, "f()")
            calls = [ir for node in f.nodes for ir in node.irs if isinstance(ir, HighLevelCall)]
            assert [(str(c.call_value), str(c.call_gas)) for c in calls] == [("1", "2")]


def test_legacy_inline_assembly_source(slither_from_solidity_source: SlitherFromSource) -> None:
    source = """
    contract C {
        function f() public {
            assembly { let x := 1 }
        }
    }
    """
    with slither_from_solidity_source(source, "0.4.24", legacy=True) as slither:
        f = _function(slither, "f()")
        assembly = [node.inline_asm for node in f.nodes if node.inline_asm is not None]
        assert len(assembly) == 1
        assert isinstance(assembly[0], str)
        assert "let x := 1" in assembly[0]


def test_documentation_flag(slither_from_solidity_source: SlitherFromSource) -> None:
    source = """
    contract C {
        /// @notice documented
        function f() public {}
        function g() public {}
    }
    """
    with slither_from_solidity_source(source, "0.6.12") as slither:
        assert _function(slither, "f()").has_documentation
        assert not _function(slither, "g()").has_documentation
