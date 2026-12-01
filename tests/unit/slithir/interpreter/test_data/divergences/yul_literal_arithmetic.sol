// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// Literal arithmetic of inline assembly was folded on rationals, like Solidity's: exp(256,
// 0x8000) crashed (more than 4300 digits) and add of two literals did not wrap (generated
// program)
contract YulLiteralArithmetic {
    function words() external pure returns (uint256 a, uint256 b, uint256 c) {
        assembly {
            a := exp(256, 0x8000)
            b := add(0x8000000000000000000000000000000000000000000000000000000000000000, 0x8000000000000000000000000000000000000000000000000000000000000001)
            c := sub(0, 1)
        }
    }
}
