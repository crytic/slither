// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;
import { Order, Ptr } from "./Types.sol";
contract C {
    function f(Order memory o) external pure returns (Ptr) { return o.toPtr().offset(0x20); }
}
