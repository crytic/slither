"""compare_compilation_units sees every part of a type, including what str() leaves out."""

import pytest

from slither.slithir.text import build_compilation_unit, compare_compilation_units


UNIT = """slithir.module {version = 1, language = vyper, compiler = "0.4.3"}

slithir.contract @C {
  slithir.state @x : TYPE {visibility = internal}
}
"""


@pytest.mark.parametrize(
    "left, right",
    [
        ("uint256[max 3]", "uint256[max 4]"),
        ("mapping<uint256, uint256[max 3]>", "mapping<uint256, uint256[max 4]>"),
        ("function() external", "function()"),
    ],
)
def test_types_that_print_alike_differ(left: str, right: str) -> None:
    differences = compare_compilation_units(
        build_compilation_unit(UNIT.replace("TYPE", left)),
        build_compilation_unit(UNIT.replace("TYPE", right)),
    )
    assert differences
