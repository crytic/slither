"""Storage slot computation without RPC: dynamic members (string) and integer 0 keys."""

from eth_abi import encode
from eth_utils import keccak

from slither.tools.read_storage.read_storage import SlitherReadStorage

SOURCE = """
pragma solidity 0.8.19;
contract R {
    struct S { uint256 a; string s; uint8 b; }
    S st;                                                 // slots 0-2
    string[] names;                                       // slot 3
    mapping(uint256 => uint256) m;                        // slot 4
    mapping(uint256 => mapping(uint256 => uint256)) mm;   // slot 5
    uint256[][] dyn;                                      // slot 6
}
"""


def _srs(sl):
    contract = sl.get_contract_from_name("R")[0]
    srs = SlitherReadStorage([contract], 20)
    srs.get_all_storage_variables()
    return contract, srs


def _mapping_slot(key: int, slot: int) -> int:
    return int.from_bytes(keccak(encode(["uint256", "uint256"], [key, slot])), "big")


def test_struct_and_array_with_string_member(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as sl:
        contract, srs = _srs(sl)
        # Used to raise SlitherException("string does not have a size")
        info = srs.get_storage_slot(
            contract.get_state_variable_from_name("st"), contract, struct_var="b"
        )
        assert info is not None
        assert (info.slot, info.size, info.offset) == (2, 8, 0)

        info = srs.get_storage_slot(contract.get_state_variable_from_name("names"), contract, key=1)
        assert info is not None
        assert info.slot == int.from_bytes(keccak((3).to_bytes(32, "big")), "big") + 1
        assert info.type_string == "string"

        srs.get_storage_layout()
        assert set(srs.slot_info) == {"st", "names", "m", "mm", "dyn"}


def test_integer_zero_keys(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as sl:
        contract, srs = _srs(sl)
        m = contract.get_state_variable_from_name("m")
        # key=0 used to be ignored (falsy) and returned the mapping's own slot
        for key in (0, "0"):
            info = srs.get_storage_slot(m, contract, key=key)
            assert info is not None
            assert info.slot == _mapping_slot(0, 4)

        mm = contract.get_state_variable_from_name("mm")
        # deep_key=0 used to fail an assertion
        expected = int.from_bytes(
            keccak(encode(["uint256", "bytes32"], [0, _mapping_slot(1, 5).to_bytes(32, "big")])),
            "big",
        )
        for deep_key in (0, "0"):
            info = srs.get_storage_slot(mm, contract, key=1, deep_key=deep_key)
            assert info is not None
            assert info.slot == expected

        dyn = contract.get_state_variable_from_name("dyn")
        # dyn[1][0] is at keccak(keccak(6) + 1); deep_key=0 used to return dyn[1]'s length slot
        outer = int.from_bytes(keccak((6).to_bytes(32, "big")), "big") + 1
        expected = int.from_bytes(keccak(outer.to_bytes(32, "big")), "big")
        for deep_key in (0, "0"):
            info = srs.get_storage_slot(dyn, contract, key=1, deep_key=deep_key)
            assert info is not None
            assert info.slot == expected
