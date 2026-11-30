pragma solidity ^0.8.20;
library Math { function abs(int256 x) internal pure returns (uint256) { return uint256(x < 0 ? -x : x); } }
