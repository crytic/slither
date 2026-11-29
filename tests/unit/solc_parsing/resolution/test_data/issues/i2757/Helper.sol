pragma solidity ^0.8.0;
import {Errors} from "./Lib.sol";
library Helper { function h(uint x) internal pure returns (uint) { if (x == 0) revert Errors.E(); return x; } }
