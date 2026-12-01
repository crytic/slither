// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.0;

// A literal-only expression is one rational constant: `-5.2 % 3` is -2.2 (the remainder takes
// the dividend's sign), not -5 % 3, and `~1 * 2` is -4, not a checked uint256 `~1` times 2
// (semanticTests constantEvaluator/negative_fractional_mod, operators/userDefined/
// operator_precendence)
contract RationalLiteralFolding {
    function fractionalMod() external pure returns (int256) {
        return int256((-(-5.2 % 3)) * 5);
    }

    function negativeMod() external pure returns (int256) {
        return -7 % 3;
    }

    function bitwiseNot() external pure returns (int256) {
        return ~1 * 2;
    }
}
