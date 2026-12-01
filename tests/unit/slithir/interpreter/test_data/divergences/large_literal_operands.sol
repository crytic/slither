// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// solc folds literal-only expressions on rationals: an operand need not fit in 256 bits.
// `(-1) ** 1e100` failed with "1e100 is too large" (crytic/slither#2646)
contract LargeLiteralOperands {
    function power() external pure returns (int256) {
        return (-1) ** 1e100;
    }

    function quotient() external pure returns (uint256) {
        return 1e100 / 1e90;
    }

    function difference() external pure returns (uint256) {
        return 2 ** 300 - 2 ** 300 + 7;
    }
}
