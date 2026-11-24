"""Analysis order of the declarations of a compilation unit."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither

SlitherFromSource = Callable[..., AbstractContextManager[Slither]]


def test_top_level_functions_without_contract(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    source = """
    error TooLarge(uint x);
    function double(uint x) pure returns (uint) {
        if (x > 100) revert TooLarge(x);
        return x * 2;
    }
    """
    for legacy in (False, True):
        if legacy:
            # Custom errors and their revert do not exist in the legacy AST (solc < 0.8)
            source = "function double(uint x) pure returns (uint) { return x * 2; }"
        with slither_from_solidity_source(source, legacy=legacy) as slither:
            compilation_unit = slither.compilation_units[0]
            (function,) = compilation_unit.functions_top_level
            assert [p.name for p in function.parameters] == ["x"]
            assert function.is_implemented
            assert function.nodes
            assert function in compilation_unit.functions
