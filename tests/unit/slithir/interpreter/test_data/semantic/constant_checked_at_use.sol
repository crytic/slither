// SPDX-License-Identifier: AGPL-3.0
// solc evaluates a constant where it is read, in the reader's checked or unchecked context
// (legacy code, and via-IR from solc 0.8.37: before, via-IR evaluates it in the context of the
// first read its code generator visits). Its arithmetic is the arithmetic of its types, not of
// rationals: (uint8(200) + 100) / 2 is 22 unchecked.
// Written for Slither in solc's semantic test format, after solc's semantic tests
// constants/constant_read_checked_then_unchecked.sol and constants/*_checked_unchecked.sol
uint8 constant TOP = uint8(200) + 200;
uint8 constant HALF = (uint8(200) + 100) / 2;

contract C {
    uint8 constant MEMBER = uint8(100) * 3;
    uint8 constant NESTED = TOP / 2;

    function checkedTop() external pure returns (uint8) {
        return TOP;
    }

    function uncheckedTop() external pure returns (uint8) {
        unchecked {
            return TOP;
        }
    }

    function checkedMember() external pure returns (uint8) {
        return MEMBER;
    }

    function uncheckedMember() external pure returns (uint8) {
        unchecked {
            return MEMBER;
        }
    }

    function checkedHalf() external pure returns (uint8) {
        return HALF;
    }

    function uncheckedHalf() external pure returns (uint8) {
        unchecked {
            return HALF;
        }
    }

    function checkedNested() external pure returns (uint8) {
        return NESTED;
    }

    function uncheckedNested() external pure returns (uint8) {
        unchecked {
            return NESTED;
        }
    }
}
// ----
// checkedTop() -> FAILURE, hex"4e487b71", 0x11
// uncheckedTop() -> 0x90
// checkedMember() -> FAILURE, hex"4e487b71", 0x11
// uncheckedMember() -> 0x2c
// checkedHalf() -> FAILURE, hex"4e487b71", 0x11
// uncheckedHalf() -> 0x16
// checkedNested() -> FAILURE, hex"4e487b71", 0x11
// uncheckedNested() -> 0x48
