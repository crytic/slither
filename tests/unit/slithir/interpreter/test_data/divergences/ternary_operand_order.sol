// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.0;

// xfail: CFG construction: a ternary inside an expression becomes an if/else whose condition runs before the operands that solc evaluates first (via-IR: the left operand of `v(1) + (c ? ..)`, legacy: the right operand of `(c ? ..) + v(1)`)
contract TernaryOperandOrder {
    uint256 t;

    function v(uint256 id) internal returns (uint256) {
        t = t * 10 + id;
        return id;
    }

    // via-IR: 123, legacy: 231
    function ternaryRight() external returns (uint256) {
        t = 0;
        v(1) + (v(2) > 0 ? v(3) : v(4));
        return t;
    }

    // via-IR: 231, legacy: 123
    function ternaryLeft() external returns (uint256) {
        t = 0;
        (v(2) > 0 ? v(3) : v(4)) + v(1);
        return t;
    }
}
