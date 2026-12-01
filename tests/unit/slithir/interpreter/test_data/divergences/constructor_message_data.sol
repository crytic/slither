// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// msg.data is empty in a constructor: the arguments are a part of the creation code (solc
// semantic test various/create_calldata.sol)
contract ConstructorMessageData {
    uint256 public length;
    bytes public data;

    constructor(uint256 x) {
        length = msg.data.length + x;
        data = msg.data;
    }
}
