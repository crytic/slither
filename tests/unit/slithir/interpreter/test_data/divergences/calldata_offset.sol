// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// `cd.offset` in assembly is the offset of the data of a calldata array (crytic/slither#1469)
contract CalldataOffset {
    function offsets(uint8 a, bytes calldata cd) external pure returns (uint256 o, uint256 l) {
        assembly {
            o := add(cd.offset, a)
            l := cd.length
        }
    }
}
