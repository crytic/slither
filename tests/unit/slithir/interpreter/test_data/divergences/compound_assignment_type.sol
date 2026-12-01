// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// `s5 &= (... ) ** 1` retyped the int32 state variable to int256, so packed writes of s5
// overwrote s6 (found by the differential fuzzer, seed 70)
contract CompoundAssignmentType {
    int32 public s5 = -20;
    uint8 public s6 = 7;

    constructor() {
        s5 = s5;
    }

    function f(int32 x) external {
        s5 &= ((-2 % type(int32).min) ** 1);
        s5 ^= x;
    }
}
