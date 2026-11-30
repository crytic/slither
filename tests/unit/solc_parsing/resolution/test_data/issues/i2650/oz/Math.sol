pragma solidity ^0.8.20;
library Math {
    enum Rounding { Floor, Ceil }
    function mulDiv(uint256 x, uint256 y, uint256 d, Rounding r) internal pure returns (uint256) { return r == Rounding.Ceil ? (x * y + d - 1) / d : x * y / d; }
}
