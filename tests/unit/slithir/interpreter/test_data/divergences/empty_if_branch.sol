// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// crytic/slither#1631: an empty true block swapped son_true and son_false of the if node
contract EmptyIfBranch {
    uint256 public w;

    function f(uint256 a, uint256 b) external {
        if (a > b) {} else w = a + b;
    }

    function g(uint256 a) external {
        if (a % 2 == 0) {} else {}
        w += 1;
    }
}
