// SPDX-License-Identifier: AGPL-3.0
// solc checks a calldata parameter lazily: at the entry point, only where it starts and that its
// items fit in the calldata; an item when it is read; every item when the parameter is copied to
// memory or encoded.
// Written for Slither in solc's semantic test format, after solc's semantic test
// array/calldata_array_bounds_check_nested_bytes.sol: the last element of `a` is not padded,
// solc only reads its first byte
contract C {
    struct S {
        uint256 a;
        bytes b;
    }

    function f(bytes[] calldata a, uint256 i) external pure returns (uint8) {
        return uint8(a[0][i]);
    }

    function g(uint256[][2][] calldata x) external pure returns (uint256) {
        x[0];
        return 23;
    }

    function count(bytes[] calldata a) external pure returns (uint256) {
        return a.length;
    }

    function itemLength(bytes[] calldata a, uint256 i) external pure returns (uint256) {
        return a[i].length;
    }

    function copy(bytes[] calldata a) external pure returns (uint256) {
        bytes[] memory m = a;
        return m.length;
    }

    function encode(bytes[] calldata a) external pure returns (uint256) {
        return abi.encode(a).length;
    }

    function small(uint8[] calldata a, uint256 i) external pure returns (uint8) {
        return a[i];
    }

    function smallCount(uint8[] calldata a) external pure returns (uint256) {
        return a.length;
    }

    function member(S calldata s) external pure returns (uint256) {
        return s.a;
    }

    function dynamicMember(S calldata s) external pure returns (uint256) {
        return s.b.length;
    }

    function sliced(uint8[] calldata a) external pure returns (uint8) {
        return a[1:][0];
    }
}
// ----
// f(bytes[],uint256): 0x40, 0, 1, 0x20, 2, hex"6162" -> 0x61
// f(bytes[],uint256): 0x40, 2, 1, 0x20, 2, hex"6162" -> FAILURE, hex"4e487b71", 0x32
// g(uint256[][2][]): 0x20, 0x01, 0x20, 0x00, 0x00 -> 23
// count(bytes[]): 0x20, 2, 0x40, 0x1000, 1, 0 -> 2
// itemLength(bytes[],uint256): 0x40, 0, 2, 0x40, 0x1000, 1, 0 -> 1
// itemLength(bytes[],uint256): 0x40, 1, 2, 0x40, 0x1000, 1, 0 -> FAILURE
// itemLength(bytes[],uint256): 0x40, 0, 1, 0x20, 0x100 -> FAILURE
// copy(bytes[]): 0x20, 2, 0x40, 0x1000, 1, 0 -> FAILURE
// encode(bytes[]): 0x20, 2, 0x40, 0x1000, 1, 0 -> FAILURE
// small(uint8[],uint256): 0x40, 1, 2, 0x101, 5 -> 5
// small(uint8[],uint256): 0x40, 0, 2, 0x101, 5 -> FAILURE
// smallCount(uint8[]): 0x20, 2, 0x101, 5 -> 2
// member((uint256,bytes)): 0x20, 7, 0x1000 -> 7
// dynamicMember((uint256,bytes)): 0x20, 7, 0x1000 -> FAILURE
// sliced(uint8[]): 0x20, 2, 0x101, 5 -> 5
