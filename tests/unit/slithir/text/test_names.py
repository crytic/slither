"""Names the SlithIR text format must write and read back unchanged."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither
from slither.slithir.text import (
    build_compilation_unit,
    compare_compilation_units,
    print_compilation_unit,
)

SlitherFromSource = Callable[..., AbstractContextManager[Slither]]

DOLLAR_SOURCE = """
struct $S { uint256 a; }
contract $C {
    uint256 public $x;
    function $f($S memory s) public returns (uint256) { return s.a + $x; }
    function g() public returns (uint256) { $S memory s; return $f(s); }
}
"""


def test_identifiers_starting_with_dollar_round_trip(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    with slither_from_solidity_source(DOLLAR_SOURCE, "0.8.19") as slither:
        unit = slither.compilation_units[0]
        for ssa in (False, True):
            text = print_compilation_unit(unit, ssa=ssa)
            assert "contract $C {" in text and "INTERNAL_CALL $C.$f($S)" in text
            rebuilt = build_compilation_unit(text)
            assert compare_compilation_units(unit, rebuilt, ssa=True) == []
            assert print_compilation_unit(rebuilt, ssa=ssa) == text
