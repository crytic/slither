pragma solidity ^0.8.0;
import {Helper} from "./Helper.sol";
import {Errors} from "./IErr.sol";
contract Vault is Errors { using Helper for uint; function f(uint x) external pure returns (uint) { return x.h(); } }
