"""Function bodies built from the typed AST, in both AST flavors."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither
from slither.core.declarations import Contract, Function


SlitherFromSource = Callable[..., AbstractContextManager[Slither]]


def _function(slither: Slither, name: str) -> Function:
    contract: Contract = slither.get_contract_from_name("C")[0]
    function = contract.get_function_from_signature(name)
    assert function is not None
    return function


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
