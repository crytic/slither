"""Function bodies built from the typed AST, in both AST flavors."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither
from tests.utils import find_function


SlitherFromSource = Callable[..., AbstractContextManager[Slither]]


def test_documentation_flag(slither_from_solidity_source: SlitherFromSource) -> None:
    source = """
    contract C {
        /// @notice documented
        function f() public {}
        function g() public {}
    }
    """
    with slither_from_solidity_source(source, "0.6.12") as slither:
        assert find_function(slither, "f()").has_documentation
        assert not find_function(slither, "g()").has_documentation
