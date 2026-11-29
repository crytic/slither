// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// The options of a call through an external function value, `fp{value: v}()`, were dropped,
// and `[this.f, this.g][i]{value: v}()` crashed the parser (solc semantic test
// functionTypes/inline_array_with_value_call_option.sol)
contract FunctionValueCallOptions {
    function f() external payable returns (uint256) {
        return msg.value;
    }

    function g() external payable returns (uint256) {
        return 2 * msg.value;
    }

    function viaVariable(uint8 v) external payable returns (uint256) {
        function() external payable returns (uint256) fp = this.f;
        return fp{value: v % 2}();
    }

    function viaArray(uint256 i) external payable returns (uint256) {
        return [this.f, this.g][i % 2]{value: 1}();
    }
}
