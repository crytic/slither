// SPDX-License-Identifier: AGPL-3.0
// xfail: interpreter: a constant is evaluated once (folded, or by its initializer's IR) and
// cached, while solc 0.8.39 evaluates it where it is read, in the reader's checked or unchecked
// context (solc 0.8.28 does not check it)
// Written for Slither in solc's semantic test format, after solc's semantic tests
// constants/constant_read_checked_then_unchecked.sol and constants/*_checked_unchecked.sol
uint8 constant TOP = uint8(200) + 200;

contract C {
    uint8 constant MEMBER = uint8(100) * 3;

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
}
// ----
// checkedTop() -> FAILURE, hex"4e487b71", 0x11
// uncheckedTop() -> 0x90
// checkedMember() -> FAILURE, hex"4e487b71", 0x11
// uncheckedMember() -> 0x2c
