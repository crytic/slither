// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.0;

// abi.decode allocates a decoded bytes value before it checks that the data holds it: a length
// whose allocation passes 2**64 - 1 panics with 0x41, a shorter one that runs past the data
// reverts without data. The interpreter reverted without data for both.
contract AbiDecodeAllocationPanic {
    function decode(uint8 shift) external pure returns (uint256) {
        uint256 length = type(uint64).max >> (shift % 8);
        bytes memory data = abi.encode(uint256(0x20), length);
        return abi.decode(data, (bytes)).length;
    }
}
