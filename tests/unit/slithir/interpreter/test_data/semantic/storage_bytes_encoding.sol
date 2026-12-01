// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format, after solc's semantic test
// array/invalid_encoding_for_storage_byte_array.sol: reading a storage `bytes` whose slot has an
// invalid encoding (a short array of 32 bytes or more, a long one of less) panics with 0x22
contract C {
    bytes public x = "abc";

    function invalidateShort() public {
        assembly { sstore(x.slot, 64) }
    }

    function invalidateLong() public {
        assembly { sstore(x.slot, 5) }
    }

    function length() public view returns (uint256) {
        return x.length;
    }

    function assign() public {
        x = "def";
    }
}
// ----
// length() -> 3
// invalidateShort() ->
// length() -> FAILURE, hex"4e487b71", 0x22
// assign() -> FAILURE, hex"4e487b71", 0x22
// invalidateLong() ->
// length() -> FAILURE, hex"4e487b71", 0x22
// assign() -> FAILURE, hex"4e487b71", 0x22
