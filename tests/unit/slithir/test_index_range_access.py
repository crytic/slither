from slither.analyses.data_dependency.data_dependency import is_dependent
from slither.core.declarations import Function
from slither.slithir.operations import Assignment, IndexRange, InitArray

SOURCE = """
pragma solidity ^0.8.19;
contract C {
    uint256 start = 4;
    uint256 end = 36;
    uint256 other = 8;

    function both(bytes calldata data) external view returns (bytes calldata) {
        return data[start:end];
    }

    function noStart(bytes calldata data) external view returns (bytes calldata) {
        return data[:end];
    }

    function ternary(bytes calldata data, bool c) external view returns (bytes calldata) {
        return data[c ? start : other:];
    }

    function arraySlice(uint256[] calldata arr) external view returns (uint256) {
        uint256[] calldata r = arr[start:end];
        return r[0];
    }
}
"""


def _index_ranges(f: Function, ssa: bool = False) -> list[IndexRange]:
    irs = f.slithir_ssa_operations if ssa else f.slithir_operations
    return [ir for ir in irs if isinstance(ir, IndexRange)]


def test_index_range_access(slither_from_solidity_source):
    with slither_from_solidity_source(SOURCE) as slither:
        c = slither.get_contract_from_name("C")[0]
        start = c.get_state_variable_from_name("start")
        end = c.get_state_variable_from_name("end")
        other = c.get_state_variable_from_name("other")

        f = c.get_function_from_signature("both(bytes)")
        data = f.parameters[0]
        (ir,) = _index_ranges(f)
        assert str(f.nodes[1].expression) == "data[start:end]"
        assert (ir.base, ir.start, ir.end) == (data, start, end)
        assert ir.read == [data, start, end]
        assert str(ir.lvalue.type) == "bytes"
        assert set(f.state_variables_read) == {start, end}
        assert is_dependent(ir.lvalue, start, f)
        assert is_dependent(ir.lvalue, end, f)

        (ir_ssa,) = _index_ranges(f, ssa=True)
        assert ir_ssa.start.non_ssa_version == start
        assert ir_ssa.end.non_ssa_version == end

        f = c.get_function_from_signature("noStart(bytes)")
        (ir,) = _index_ranges(f)
        assert (ir.start, ir.end) == (None, end)
        assert ir.read == [f.parameters[0], end]

        f = c.get_function_from_signature("ternary(bytes,bool)")
        assert {ir.start for ir in _index_ranges(f)} == {start, other}

        f = c.get_function_from_signature("arraySlice(uint256[])")
        (ir,) = _index_ranges(f)
        assert not any(isinstance(op, InitArray) for op in f.slithir_operations)
        assert any(
            isinstance(op, Assignment) and op.rvalue == ir.lvalue for op in f.slithir_operations
        )
