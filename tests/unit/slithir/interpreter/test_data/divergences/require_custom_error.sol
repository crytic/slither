// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// The error operand of require(bool,error) was lowered as `revert E(...)`, an unconditional
// revert before the require (crytic/slither#3163 reentrancy false negative)
contract RequireCustomError {
    error TooSmall(uint256 value, uint256 calls);

    uint256 public calls;
    uint256 public total;

    function bump() internal returns (uint256) {
        calls += 1;
        return calls;
    }

    function add(uint256 value) external {
        require(value > 3, TooSmall(value, bump()));
        total += value;
    }
}
