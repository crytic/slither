// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.0;

// Assigning a whole uint8[4] rewrites its slot: the bytes past the four elements become zero.
// The interpreter wrote the elements one by one and kept the bytes above them.
contract PackedArrayAssignmentClearsSlot {
    uint8[4] internal small;

    function dirty(uint256 word) external {
        assembly {
            sstore(small.slot, word)
        }
    }

    function assign(uint8 a) external {
        small = [a, 2, 3, 4];
    }

    function word() external view returns (uint256 w) {
        assembly {
            w := sload(small.slot)
        }
    }
}
