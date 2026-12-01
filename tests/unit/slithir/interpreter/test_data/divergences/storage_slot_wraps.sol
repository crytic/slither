// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// The slot of a member or an element wraps at 2**256 (solc semantic test
// structs/copy_recursive_struct_overlap_member_offset_wraps)
contract StorageSlotWraps {
    struct Pair {
        uint256 first;
        uint256[] items;
    }

    function f(uint8 value) external returns (uint256, uint256) {
        Pair storage p;
        assembly {
            p.slot := not(0)
        }
        p.items.push(value);
        p.first = 3;
        return (p.items[0], p.first);
    }
}
