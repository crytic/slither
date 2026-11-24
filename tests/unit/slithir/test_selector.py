from pathlib import Path
from slither import Slither
from slither.slithir.operations import Assignment
from slither.slithir.variables import Constant

TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data"


# Selectors are bytesN constants, written in hex
func_to_results = {
    "returnEvent()": "0x24ec1d3ff24c2f6ff210738839dbc339cd45a5294d85c79361016243157aae7b",
    "returnError()": "0x0d5e7082",
    "returnFunctionFromContract()": "0x350c530b",
    "returnFunction()": "0x350c530b",
    "returnFunctionWithStructure()": "0x5548ce9d",
    "returnFunctionThroughLocaLVar()": "0xe16b4a9b",
}


def test_enum_max_min(solc_binary_path) -> None:
    solc_path = solc_binary_path("0.8.19")
    slither = Slither(Path(TEST_DATA_DIR, "selector.sol").as_posix(), solc=solc_path)

    contract = slither.get_contract_from_name("Test")[0]

    for func_name, value in func_to_results.items():
        f = contract.get_function_from_signature(func_name)
        assignment = f.slithir_operations[0]
        assert (
            isinstance(assignment, Assignment)
            and isinstance(assignment.rvalue, Constant)
            and assignment.rvalue.value == value
        )
