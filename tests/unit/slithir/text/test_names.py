"""Names the SlithIR text format must write and read back unchanged."""

from collections.abc import Callable
from contextlib import AbstractContextManager

import pytest

from slither import Slither
from slither.slithir.text import (
    build_compilation_unit,
    compare_compilation_units,
    print_compilation_unit,
)
from slither.slithir.text.printer import IRTextPrintError, format_operand, function_ref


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
            assert "slithir.contract @$C {" in text and "slithir.call @$C.$f($S)" in text
            rebuilt = build_compilation_unit(text)
            assert compare_compilation_units(unit, rebuilt, ssa=True) == []
            assert print_compilation_unit(rebuilt, ssa=ssa) == text


QUOTED = """slithir.module {version = 1, language = solidity, compiler = "0.8.28"}

slithir.contract @C {
  slithir.enum @E("a b", c)
  slithir.state @"x y" : uint256 {visibility = internal}
  slithir.func public @"f g"() {
  ^bb0 entry_point:
    slithir.exit
  }
}
"""


def test_quoted_declaration_names_round_trip() -> None:
    assert print_compilation_unit(build_compilation_unit(QUOTED)) == QUOTED


def test_unquotable_names_in_references_are_rejected() -> None:
    contract = build_compilation_unit(QUOTED).contracts[0]
    with pytest.raises(IRTextPrintError, match="'x y' cannot be written"):
        format_operand(contract.state_variables[0])
    with pytest.raises(IRTextPrintError, match="'f g' cannot be written"):
        function_ref(contract.functions[0])
