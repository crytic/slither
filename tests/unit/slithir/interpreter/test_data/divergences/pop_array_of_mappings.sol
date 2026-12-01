// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.0;

// `pop` on an array of mappings deletes the last element, which leaves the mapping's entries
// in place: the interpreter refused to delete a storage mapping.
contract PopArrayOfMappings {
    mapping(uint256 => uint256)[] internal tables;

    function grow(uint8 key, uint8 value) external {
        tables.push()[key] = value;
    }

    function shrink() external {
        if (tables.length > 0) tables.pop();
    }

    function read(uint8 key) external returns (uint256) {
        tables.push();
        return tables[tables.length - 1][key];
    }
}
