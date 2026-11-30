// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// `new D({_y: 10, _x: 20})` passed its arguments in the order written (crytic/slither#2128)
contract D {
    uint256 public x;
    uint256 public y;

    constructor(uint256 _x, uint256 _y) {
        x = _x;
        y = _y;
    }
}

contract NamedConstructorArguments {
    function create(uint8 a, uint8 b) external returns (uint256) {
        D d = new D({_y: a, _x: b});
        return d.x() * 1000 + d.y();
    }
}
