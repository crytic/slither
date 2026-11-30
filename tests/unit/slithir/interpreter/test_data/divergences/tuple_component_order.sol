// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// crytic/slither#2810: the components of a tuple are evaluated left to right, so `a` gets the
// value of index before the increment
contract TupleComponentOrder {
    uint256 public index;
    uint256 public a;
    uint256 public b;

    function f() external {
        (a, b) = (index, ++index);
    }

    function g(uint256 x) external returns (uint256, uint256) {
        uint256 y = x % 100;
        (uint256 p, uint256 q) = (y, y++);
        return (p + y, q);
    }
}
