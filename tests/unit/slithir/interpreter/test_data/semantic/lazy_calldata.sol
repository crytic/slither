// SPDX-License-Identifier: AGPL-3.0
// xfail: interpreter: calldata is ABI-decoded and validated eagerly at the entry point, while
// solc checks a calldata array element when it is accessed
// Written for Slither in solc's semantic test format, after solc's semantic test
// array/calldata_array_bounds_check_nested_bytes.sol: the last element of `a` is not padded,
// solc only reads its first byte
contract C {
    function f(bytes[] calldata a, uint256 i) external pure returns (uint8) {
        return uint8(a[0][i]);
    }

    function g(uint256[][2][] calldata x) external pure returns (uint256) {
        x[0];
        return 23;
    }
}
// ----
// f(bytes[],uint256): 0x40, 0, 1, 0x20, 2, hex"6162" -> 0x61
// f(bytes[],uint256): 0x40, 2, 1, 0x20, 2, hex"6162" -> FAILURE, hex"4e487b71", 0x32
// g(uint256[][2][]): 0x20, 0x01, 0x20, 0x00, 0x00 -> 23
