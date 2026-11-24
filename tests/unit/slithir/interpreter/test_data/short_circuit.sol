// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;
contract ShortCircuit {
    uint256[] public values;
    uint256 public calls;
    function bump() internal returns (bool) { calls += 1; return true; }
    function guarded(uint256 i) external view returns (bool) { return i < values.length && values[i] == 7; }
    function effect(bool c) external returns (bool) { return c && bump(); }
    function orEffect(bool c) external returns (bool) { bool r = c || bump(); return r; }
    function division(uint256 a, uint256 b) external pure returns (bool) { return b != 0 && a / b > 1; }
    function loop(uint256 n) external returns (uint256 i) { values.push(7); while (i < values.length && values[i] == 7 && i < n) { i++; } }
}

