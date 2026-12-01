// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// Since 0.8.10 solc skips the check that the callee has code when the call returns data: a
// precompile answers, an account without code fails in the decoder (solc semantic test
// functionCall/precompile_extcodesize_check.sol)
interface Identity {
    function echo(uint256 value) external pure returns (uint256);
}

interface Silent {
    function nothing(uint256 value) external pure;
}

contract CallReturningSkipsCodeCheck {
    function identity(uint256 value) external pure returns (uint256) {
        return Identity(address(4)).echo(value);
    }

    function withoutCode(uint256 value) external pure returns (uint256) {
        return Identity(address(0x1234)).echo(value);
    }

    function nothing(uint256 value) external pure {
        Silent(address(4)).nothing(value);
    }
}
