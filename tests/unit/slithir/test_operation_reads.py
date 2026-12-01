from collections import namedtuple
from pathlib import Path

from slither import Slither
from slither.slithir.operations import NewContract, Operation


TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data"


def check_num_local_vars_read(function, slithir_op: type[Operation], num_reads_expected: int):
    for node in function.nodes:
        for operation in node.irs:
            if isinstance(operation, slithir_op):
                assert len(operation.read) == num_reads_expected
                assert len(node.local_variables_read) == num_reads_expected


def check_num_states_vars_read(function, slithir_op: type[Operation], num_reads_expected: int):
    for node in function.nodes:
        for operation in node.irs:
            if isinstance(operation, slithir_op):
                assert len(operation.read) == num_reads_expected
                assert len(node.state_variables_read) == num_reads_expected


OperationTest = namedtuple("OperationTest", "contract_name slithir_op")

OPERATION_TEST = [OperationTest("NewContract", NewContract)]


def test_operation_reads(solc_binary_path) -> None:
    """
    Every slithir operation has its own contract and reads all local and state variables in readAllLocalVariables and readAllStateVariables, respectively.
    """
    solc_path = solc_binary_path("0.8.15")
    slither = Slither(Path(TEST_DATA_DIR, "operation_reads.sol").as_posix(), solc=solc_path)

    for op_test in OPERATION_TEST:
        print(op_test)
        available = slither.get_contract_from_name(op_test.contract_name)
        assert len(available) == 1
        target = available[0]

        num_state_variables = len(target.state_variables_ordered)
        state_function = target.get_function_from_signature("readAllStateVariables()")
        check_num_states_vars_read(state_function, op_test.slithir_op, num_state_variables)

        local_function = target.get_function_from_signature("readAllLocalVariables()")
        num_local_vars = len(local_function.local_variables)
        check_num_local_vars_read(local_function, op_test.slithir_op, num_local_vars)


READ_VARIABLES_SOURCE = """
pragma solidity 0.8.19;

contract C {
    uint n;

    function f(uint x) public returns (uint) {
        uint y = x + 1;
        require(msg.sender != address(0));
        return y * n;
    }
}
"""


def test_read_variables(slither_from_solidity_source) -> None:
    """read_variables is read without the constants, the Solidity variables and the types"""
    with slither_from_solidity_source(READ_VARIABLES_SOURCE) as sl:
        function = sl.get_contract_from_name("C")[0].get_function_from_signature("f(uint256)")
        assert function is not None
        reads = [
            ([str(v) for v in ir.read], [str(v) for v in ir.read_variables])
            for node in function.nodes
            for ir in node.irs
        ]
        assert (["x", "1"], ["x"]) in reads
        assert any("msg.sender" in read and "msg.sender" not in kept for read, kept in reads)
        assert (["y", "n"], ["y", "n"]) in reads
        for node in function.nodes:
            for ir in node.irs_ssa:
                assert all(v in ir.read for v in ir.read_variables)
