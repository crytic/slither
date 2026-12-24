// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;

// 有趣的 comment with non-ASCII characters before the contract
/* café ☕ */ contract
A {
    // café ☕ inside the contract too
    /* café ☕ */ uint256 public
    x;

    /* café ☕ */ function	f() public {
        x = 1;
    }
}
