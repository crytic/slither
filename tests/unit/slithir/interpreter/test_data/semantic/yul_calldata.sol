// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format: calldata in inline assembly. A calldata
// parameter is its offset in the calldata (`x.offset` and `x.length` for dynamic arrays and bytes)
contract C {
    function raw(uint256 a, uint256 b) public pure returns (uint256 size, uint256 second, bytes4 sel) {
        assembly {
            size := calldatasize()
            second := calldataload(36)
            sel := shl(224, shr(224, calldataload(0)))
        }
    }

    function offsets(uint256 a, bytes calldata b, uint256[2] calldata c) public pure returns (uint256, uint256, uint256, uint256) {
        uint256 bo;
        uint256 bl;
        uint256 co;
        uint256 first;
        assembly {
            bo := b.offset
            bl := b.length
            co := c
            first := calldataload(b.offset)
        }
        return (bo, bl, co, first);
    }

    function copy(bytes calldata b) public pure returns (bytes memory r) {
        assembly {
            r := mload(0x40)
            mstore(r, b.length)
            calldatacopy(add(r, 32), b.offset, b.length)
            mstore(0x40, add(add(r, 32), and(add(b.length, 31), not(31))))
        }
    }
}
// ----
// raw(uint256,uint256): 1, 2 -> 68, 2, 0x04bc34e200000000000000000000000000000000000000000000000000000000
// offsets(uint256,bytes,uint256[2]): 1, 0x80, 3, 4, 3, "abc" -> 0xa4, 3, 0x44, 0x6162630000000000000000000000000000000000000000000000000000000000
// copy(bytes): 0x20, 3, "xyz" -> 0x20, 3, "xyz"
