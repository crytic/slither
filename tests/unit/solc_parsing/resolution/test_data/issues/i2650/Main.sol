pragma solidity ^0.8.20;
// crytic/slither#2650: two libraries named Math, one imported under an alias
import { Math } from "./other/Math.sol";
import { Math as OzMath } from "./oz/Math.sol";
import { VaultBase } from "./VaultBase.sol";
contract Zaros is VaultBase {
    function g(int256 x) external pure returns (uint256) { return Math.abs(x) + _convert(1, OzMath.Rounding.Floor); }
}
