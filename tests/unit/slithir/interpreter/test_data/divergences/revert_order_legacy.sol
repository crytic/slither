// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.0;

// The legacy code generator evaluates the right operand first: with x == 0 and y > 1 it panics
// on the overflow (0x11), via-IR on the division by zero (0x12). SlithIR kept the source order
// of operands without side effects (differential fuzzer, seed 142).
contract RevertOrderLegacy {
    function f(uint256 x, uint256 y) external pure returns (uint256) {
        return (10 / x) + (y * type(uint256).max);
    }

    function g(int64 s, bool c) external pure returns (int64) {
        return ((s - s) % (c ? s : s)) & (int64(-9223372036854775807) * s);
    }
}
