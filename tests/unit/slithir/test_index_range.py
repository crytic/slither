"""Calldata slices are an IndexRange operation."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither
from slither.analyses.data_dependency.data_dependency import is_dependent
from slither.core.declarations import Function, SolidityVariableComposed
from slither.core.solidity_types import ArrayType, ElementaryType
from slither.slithir.operations import IndexRange
from slither.slithir.utils.ssa_verifier import verify_function_ssa
from slither.slithir.variables import Constant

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


def test_slices_are_index_range_operations(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    for version in ("0.8.19", "0.7.6"):
        with slither_from_solidity_source(SOURCE, version) as slither:
            f = _function(slither)
            slices = [ir for node in f.nodes for ir in node.irs if isinstance(ir, IndexRange)]
            data, end, values = f.parameters
            head = [ir for ir in slices if ir.base == data]
            assert len(head) == 1 and head[0].start is None and head[0].end == end
            whole = [ir for ir in slices if ir.base == SolidityVariableComposed("msg.data")]
            assert len(whole) == 1 and whole[0].end is None
            start = whole[0].start
            assert isinstance(start, Constant) and start.value == 4
            items = [ir for ir in slices if ir.base == values]
            assert len(items) == 1
            # A slice has the type of what it slices
            assert head[0].lvalue is not None and head[0].lvalue.type == ElementaryType("bytes")
            assert items[0].lvalue is not None and isinstance(items[0].lvalue.type, ArrayType)
            assert "head = data[:end]" in [str(n.expression) for n in f.nodes]
            local = f.get_local_variable_from_name("head")
            assert local is not None
            assert is_dependent(local, data, f) and is_dependent(local, end, f)
            assert verify_function_ssa(f) == []


def test_slice_of_a_call_result_is_typed(slither_from_solidity_source: SlitherFromSource) -> None:
    """The base of `_payload(data)[4:]` is typed only by type propagation, after lowering"""
    source = """
    contract D {
        function _payload(bytes calldata data) internal pure returns (bytes calldata) {
            return data[1:];
        }
        function g(bytes calldata data) external pure returns (bytes memory) {
            return _payload(data)[4:];
        }
    }
    """
    with slither_from_solidity_source(source) as slither:
        function = slither.get_contract_from_name("D")[0].get_function_from_signature("g(bytes)")
        assert function is not None
        slices = [ir for ir in function.slithir_operations if isinstance(ir, IndexRange)]
        assert len(slices) == 1
        assert slices[0].lvalue.type == ElementaryType("bytes")
