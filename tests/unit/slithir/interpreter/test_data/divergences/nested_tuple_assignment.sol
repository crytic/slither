// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// `(a, (b, c)) = (x, (y, z))` crashed the IR generation: a nested tuple of targets was assigned
// as one variable (solc semantic tests types/nested_tuples.sol, types/tuple_assign_*.sol)
contract NestedTupleAssignment {
    uint256 public s;

    function pair(uint256 x) internal pure returns (uint256, uint256) {
        return (x + 1, x + 2);
    }

    function f(uint256 x, uint256 y) external returns (uint256, uint256, uint256) {
        uint256 a = x % 1000;
        uint256 b = y % 1000;
        uint256 c;
        (a, (b, c)) = (b, (a, 7));
        (s, (c, )) = (c, pair(a));
        return (a, b, c);
    }
}
