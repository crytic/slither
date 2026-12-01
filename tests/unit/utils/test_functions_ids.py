from pathlib import Path
from slither import Slither

# % solc functions_ids.sol --hashes
# ======= functions_ids.sol:C =======
# Function signatures:
# 0dbe671f: a()
# 4a1f689d: a_array(uint256)
# 98fc2aa5: arrayOfMappings(uint256,uint256)
# 4ea7a557: b_mapping_of_array(address,uint256)
# 3c0af344: contractMap(address)
# 20969954: function_with_array(((uint256,uint256),uint256)[],(uint256,(uint256,uint256)))
# 1c039831: function_with_struct(((uint256,uint256),uint256))
# 37e66bae: mapping_of_double_array_of_struct(address,uint256,uint256)
# f29872a8: multiDimensionalArray(uint256,uint256)
# 9539e3c8: normalMappingArrayField(uint256,uint256)
# 87c3dbb6: outer()
# df201a46: simple()
# 5a20851f: stateMap(uint16)

# {"contracts":{"functions_ids.sol:C":{"hashes":{"a()":"0dbe671f","a_array(uint256)":"4a1f689d","arrayOfMappings(uint256,uint256)":"98fc2aa5","b_mapping_of_array(address,uint256)":"4ea7a557","contractMap(address)":"3c0af344","function_with_array(((uint256,uint256),uint256)[],(uint256,(uint256,uint256)))":"20969954","function_with_struct(((uint256,uint256),uint256))":"1c039831","mapping_of_double_array_of_struct(address,uint256,uint256)":"37e66bae","multiDimensionalArray(uint256,uint256)":"f29872a8","normalMappingArrayField(uint256,uint256)":"9539e3c8","outer()":"87c3dbb6","simple()":"df201a46","stateMap(uint16)":"5a20851f"}},"functions_ids.sol:Contract":{"hashes":{}}},"version":"0.7.0+commit.9e61f92b.Darwin.appleclang"}
from slither.utils.function import get_function_id

signatures = {
    "a()": "0dbe671f",
    "a_array(uint256)": "4a1f689d",
    "arrayOfMappings(uint256,uint256)": "98fc2aa5",
    "b_mapping_of_array(address,uint256)": "4ea7a557",
    "contractMap(address)": "3c0af344",
    "function_with_array(((uint256,uint256),uint256)[],(uint256,(uint256,uint256)))": "20969954",
    "function_with_struct(((uint256,uint256),uint256))": "1c039831",
    "mapping_of_double_array_of_struct(address,uint256,uint256)": "37e66bae",
    "multiDimensionalArray(uint256,uint256)": "f29872a8",
    "normalMappingArrayField(uint256,uint256)": "9539e3c8",
    "outer()": "87c3dbb6",
    "simple()": "df201a46",
    "stateMap(uint16)": "5a20851f",
}

TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data"


def test_functions_ids(solc_binary_path) -> None:
    solc_path = solc_binary_path("0.7.0")
    file = Path(TEST_DATA_DIR, "functions_ids.sol").as_posix()
    sl = Slither(file, solc=solc_path)
    contracts_c = sl.get_contract_from_name("C")
    assert len(contracts_c) == 1
    contract_c = contracts_c[0]

    for sig, hashes in signatures.items():
        func = contract_c.get_function_from_signature(sig)
        if not func:
            var_name = sig[: sig.find("(")]
            var = contract_c.get_state_variable_from_name(var_name)
            assert var
            assert get_function_id(var.solidity_signature) == int(hashes, 16)
        else:
            assert get_function_id(func.solidity_signature) == int(hashes, 16)


def _abi_type(parameter: dict) -> str:
    """The canonical type of an ABI parameter, with tuples written out"""
    abi_type: str = parameter["type"]
    if not abi_type.startswith("tuple"):
        return abi_type
    components = ",".join(_abi_type(c) for c in parameter["components"])
    return f"({components})" + abi_type[len("tuple") :]


def test_signatures_match_the_abi(solc_binary_path) -> None:
    """Each public function has the signature solc gives it in the ABI"""
    file = Path(TEST_DATA_DIR, "signature_types.sol").as_posix()
    sl = Slither(file, solc=solc_binary_path("0.8.28"))
    (contract,) = sl.get_contract_from_name("Signatures")
    unit = contract.compilation_unit.crytic_compile_compilation_unit
    (source_unit,) = unit.source_units.values()
    expected = {
        entry["name"] + "(" + ",".join(_abi_type(p) for p in entry["inputs"]) + ")"
        for entry in source_unit.abi("Signatures")
        if entry["type"] == "function"
    }
    assert {f.solidity_signature for f in contract.functions_entry_points} == expected


def test_error_signatures_match_the_abi(solc_binary_path) -> None:
    """Each custom error has the signature solc gives it in the ABI"""
    file = Path(TEST_DATA_DIR, "signature_types.sol").as_posix()
    sl = Slither(file, solc=solc_binary_path("0.8.28"))
    (contract,) = sl.get_contract_from_name("Signatures")
    unit = contract.compilation_unit.crytic_compile_compilation_unit
    (source_unit,) = unit.source_units.values()
    expected = {
        entry["name"] + "(" + ",".join(_abi_type(p) for p in entry["inputs"]) + ")"
        for entry in source_unit.abi("Signatures")
        if entry["type"] == "error"
    }
    assert {e.solidity_signature for e in contract.custom_errors} == expected


def test_recursive_structure_signature_terminates(solc_binary_path) -> None:
    file = Path(TEST_DATA_DIR, "signature_types.sol").as_posix()
    sl = Slither(file, solc=solc_binary_path("0.8.28"))
    (contract,) = sl.get_contract_from_name("Signatures")
    (function,) = [f for f in contract.functions if f.name == "fNode"]
    assert function.solidity_signature == "fNode((uint256,Node[]))"
