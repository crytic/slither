from pathlib import Path

from Crypto.Hash import keccak

from slither import Slither
from slither.printers.guidance.echidna import ConstantValue, _extract_constants


TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data"


def test_enum_max_min(solc_binary_path) -> None:
    solc_path = solc_binary_path("0.8.19")
    slither = Slither(Path(TEST_DATA_DIR, "constantfolding.sol").as_posix(), solc=solc_path)

    contracts = slither.get_contract_from_name("A")

    constants = _extract_constants(contracts)[0]["A"]["use()"]

    assert set(constants) == {
        ConstantValue(value="2", type="uint256"),
        ConstantValue(value="10", type="uint256"),
        ConstantValue(value="100", type="uint256"),
        ConstantValue(value="4294967295", type="uint32"),
    }


def test_bytes_constants_are_their_bytes(solc_binary_path) -> None:
    slither = Slither(
        Path(TEST_DATA_DIR, "bytes_constants.sol").as_posix(), solc=solc_binary_path("0.8.19")
    )
    contracts = slither.get_contract_from_name("BytesConstants")

    constants = _extract_constants(contracts)[0]["BytesConstants"]["use()"]

    def bytes32_value(raw: bytes) -> ConstantValue:
        return ConstantValue(value="0x" + raw.ljust(32, b"\0").hex(), type="bytes32")

    hash_of_hex = keccak.new(digest_bits=256, data=bytes.fromhex("aaeeaa")).digest()
    assert bytes32_value(b"0xaaeeaa") in constants
    assert bytes32_value(bytes.fromhex("aaeeaa")) in constants
    assert bytes32_value(b"UmbrellaFeeds") in constants
    assert bytes32_value(hash_of_hex) in constants


INT_COMPARISON = """
pragma solidity 0.8.19;
contract C {
    function f(int x) public pure returns (bool) { return x == 123; }
}
"""


def test_constant_has_the_type_of_its_operand(slither_from_solidity_source) -> None:
    """A number compared with an int256 is an int256 (crytic/slither#466)"""
    with slither_from_solidity_source(INT_COMPARISON) as slither:
        constants = _extract_constants(slither.get_contract_from_name("C"))[0]["C"]["f(int256)"]
        assert ConstantValue(value="123", type="int256") in constants
