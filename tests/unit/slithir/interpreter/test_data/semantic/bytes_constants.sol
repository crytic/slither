// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format, after solc's semantic test
// constants/constants_at_file_level_referencing.sol: a top level bytes constant initialized with
// another one folds to its byte string, not to a number, and a byte of it folds to its value
bytes constant a = b;
bytes constant b = hex"030102";
uint256 constant c = uint8(a[0]) + 2;

contract C {
    function f() public pure returns (bytes memory) {
        return a;
    }

    function g() public pure returns (bytes memory) {
        return b;
    }

    function h() public pure returns (uint256) {
        return c;
    }
}
// ----
// f() -> 0x20, 3, "\x03\x01\x02"
// g() -> 0x20, 3, "\x03\x01\x02"
// h() -> 5
