pragma solidity ^0.8.20;
import { Math } from "./oz/Math.sol";
abstract contract VaultBase {
    function _convert(uint256 a, Math.Rounding r) internal pure returns (uint256) { return Math.mulDiv(a, 2, 3, r); }
}
