pragma solidity 0.8.28;

contract MemorySafeComment {
    function bad0() external pure returns (uint256 p) {
        // @solidity memory-safe-assembly
        assembly {
            p := mload(0x40)
        }
    }

    function bad1() external pure returns (uint256 p) {
        /* @solidity memory-safe-assembly */
        assembly {
            p := mload(0x40)
        }
    }

    function good0() external pure returns (uint256 p) {
        /// @solidity memory-safe-assembly
        assembly {
            p := mload(0x40)
        }
    }

    function good1() external pure returns (uint256 p) {
        /** @solidity memory-safe-assembly */
        assembly {
            p := mload(0x40)
        }
    }

    function good2() external pure returns (uint256 p) {
        assembly ("memory-safe") {
            p := mload(0x40)
        }
    }

    // The comment belongs to an earlier statement, not to the block
    function good3() external pure returns (uint256 p) {
        // @solidity memory-safe-assembly
        p = 1;
        assembly {
            p := mload(0x40)
        }
    }
}
