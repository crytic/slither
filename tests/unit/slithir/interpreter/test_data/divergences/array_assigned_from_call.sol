// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// `tester = f()` with f returning an array was lowered as the array literal `[f()]` when the
// type of the call result was not known yet (solc semantic test array/inline_array_return.sol)
contract ArrayAssignedFromCall {
    uint8[] tester;

    function f(uint8 x) internal pure returns (uint8[3] memory r) {
        r[0] = x;
        r[2] = x + 1;
    }

    function set(uint8 x) external returns (uint256) {
        tester = f(x % 100);
        return tester.length;
    }

    function get(uint256 i) external view returns (uint8) {
        return tester[i % 3];
    }
}
