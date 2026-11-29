// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// An array literal was lowered as a tuple of its elements unless it was assigned or indexed:
// `return [x, 2, 3]` returned three values instead of one array (solc semantic test
// smoke/arrays.sol)
contract ArrayLiteralValue {
    function f(uint8 x) external pure returns (uint8[3] memory) {
        return [x, 2, 3];
    }

    function g(bool b) external pure returns (bytes memory) {
        return abi.encode([b, !b]);
    }
}
