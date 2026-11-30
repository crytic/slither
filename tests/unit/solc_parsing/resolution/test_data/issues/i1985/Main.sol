// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.19;

import {Checkpoints} from "./wrapper/Checkpoints.sol";

contract Limits {
    using Checkpoints for Checkpoints.Trace;

    mapping(bytes32 => Checkpoints.Trace) internal limits;

    function set(bytes32 id, uint256 amount) external {
        limits[id].push(uint48(block.timestamp), amount);
    }

    function latest(bytes32 id) external view returns (uint48) {
        return limits[id].latest();
    }
}
