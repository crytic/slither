"""Expressions built from the typed AST."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither
from slither.core.expressions import BinaryOperation
from slither.slithir.operations import InternalCall

SlitherFromSource = Callable[..., AbstractContextManager[Slither]]

STATE_INITIALIZER = """
uint256 constant X = 2;
bool constant TOP = X > 1 && X - 1 > 0;
contract C {
    uint256[] values;
    bool constant B = X > 1 && X - 1 > 0;
    bool s = g() && h();
    function g() internal returns (bool) { return true; }
    function h() internal view returns (bool) { return values.length > 0; }
}
"""


def test_short_circuit_outside_function_bodies(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    """Initializers have no control flow to branch on: && and || stay binary operations"""
    with slither_from_solidity_source(STATE_INITIALIZER, "0.8.30") as slither:
        contract = slither.get_contract_from_name("C")[0]
        variables = [*contract.state_variables, *slither.compilation_units[0].variables_top_level]
        initializers = {v.name: v.expression for v in variables}
        for name in ("B", "s", "TOP"):
            assert isinstance(initializers[name], BinaryOperation), name

        constructor = contract.get_function_from_signature("slitherConstructorVariables()")
        assert constructor is not None
        calls = [
            ir.function.name
            for node in constructor.nodes
            for ir in node.irs
            if isinstance(ir, InternalCall)
        ]
        assert calls == ["g", "h"]
