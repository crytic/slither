// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;
// crytic/slither#2204: a struct named like the base's struct, imported under an alias
import { Base, ConstructorParams as BaseParams } from "./Base.sol";
struct ConstructorParams { address owner; uint8 decimals; uint256 scale; }
contract Derived is Base {
    address public owner;
    uint256 public total;
    constructor(ConstructorParams memory p) Base(BaseParams(address(1))) { owner = p.owner; }
    function build() public pure returns (ConstructorParams memory) { return ConstructorParams(address(2), 18, 1e18); }
    function deposit(uint256 amount) external { total += amount; }
}
