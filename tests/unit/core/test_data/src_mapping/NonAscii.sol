// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;

// 有趣的 comment with non-ASCII characters before the contract
contract A {
    // café ☕ inside the contract too
    uint256 public x;

    function f() public {
        x = 1;
    }
}
