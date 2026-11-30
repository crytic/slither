// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// A conditional of functions was typed with the first function: `(c ? this.f : this.g)
// .selector` was f's selector whatever c, and calling `(c ? x : y)(v)` crashed the IR
// conversion (solc semantic tests functionTypes/selector_ternary.sol and
// functionCall/conditional_with_arguments.sol)
contract FunctionConditional {
    function f() external {}

    function g() external {}

    function x(uint256 v) internal pure returns (uint256) {
        return v + 1;
    }

    function y(uint256 v) internal pure returns (uint256) {
        return v * 2;
    }

    function selector(bool c) external view returns (bytes4) {
        return (c ? this.f : this.g).selector;
    }

    function call(bool c, uint8 v) external pure returns (uint256) {
        return (c ? x : y)(v);
    }
}
