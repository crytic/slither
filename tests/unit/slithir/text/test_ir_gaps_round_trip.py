"""The SlithIR text format keeps anonymous events, function type visibilities, calldata slices
and base constructor calls (implicit constructors included)."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither
from slither.core.solidity_types import FunctionType
from slither.slithir.operations import IndexRange
from slither.slithir.text import (
    build_compilation_unit,
    compare_compilation_units,
    print_compilation_unit,
)

SlitherFromSource = Callable[..., AbstractContextManager[Slither]]

SOURCE = """
contract A {
    constructor(uint256 x) {}
}
contract B is A(1) {
    event Raw(uint256 indexed x) anonymous;
    function() external returns (uint256) pointer;
    function f(bytes calldata data) external returns (bytes memory) {
        emit Raw(data.length);
        pointer = this.g;
        return data[1:];
    }
    function g() external pure returns (uint256) {
        return 1;
    }
}
"""


def test_ir_gaps_round_trip(slither_from_solidity_source: SlitherFromSource) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.19") as slither:
        unit = slither.compilation_units[0]
        for ssa in (False, True):
            text = print_compilation_unit(unit, ssa=ssa)
            assert "event Raw(%x: uint256 indexed) anonymous" in text
            assert "state pointer: function() external returns(uint256) internal" in text
            assert "INDEX_RANGE %data start 1:uint256" in text
            assert "function constructor() public implicit kind constructor" in text
            assert "base_constructor_call contract A" in text
            rebuilt = build_compilation_unit(text)
            assert compare_compilation_units(unit, rebuilt, ssa=True) == []
            assert print_compilation_unit(rebuilt, ssa=ssa) == text
            b = next(c for c in rebuilt.contracts if c.name == "B")
            assert [e.anonymous for e in b.events] == [True]
            pointer = b.get_state_variable_from_name("pointer")
            assert pointer is not None and isinstance(pointer.type, FunctionType)
            assert pointer.type.is_external
            constructor = b.constructors_declared
            assert constructor is not None and constructor.is_implicit_constructor
            f = b.get_function_from_signature("f(bytes)")
            assert f is not None
            assert any(isinstance(ir, IndexRange) for node in f.nodes for ir in node.irs)
