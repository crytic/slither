"""Data dependency through calldata slices."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither
from slither.analyses.data_dependency.data_dependency import is_dependent
from slither.core.declarations import Function


SlitherFromSource = Callable[..., AbstractContextManager[Slither]]

SOURCE = """
contract C {
    function f(bytes calldata data, uint256 end, uint256[] calldata values)
        external pure returns (bytes memory, bytes memory, uint256[] memory)
    {
        bytes calldata head = data[:end];
        bytes memory whole = msg.data[4:];
        uint256[] memory items = values[1:end];
        return (head, whole, items);
    }
}
"""


def _function(slither: Slither) -> Function:
    function = slither.get_contract_from_name("C")[0].get_function_from_signature(
        "f(bytes,uint256,uint256[])"
    )
    assert function is not None
    return function


def test_slices_depend_on_their_bounds(slither_from_solidity_source: SlitherFromSource) -> None:
    """The IR of slices is in the snapshot of test_data/ir/types.sol"""
    with slither_from_solidity_source(SOURCE) as slither:
        f = _function(slither)
        data, end, _ = f.parameters
        local = f.get_local_variable_from_name("head")
        assert local is not None
        assert is_dependent(local, data, f) and is_dependent(local, end, f)
