// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// solc checks that the head of a dynamically encoded calldata item fits in the calldata: for
// a static array of dynamic items, all its offsets, not one word (solc semantic test
// abicoder/calldataDecoding/array/calldata_array_dynamic_static_short_reencode_v2.sol)
contract CalldataTailSize {
    function decode(uint256[][2][] calldata x) external pure returns (uint256) {
        return x[0][1].length;
    }

    function reencode(uint256[][2][] calldata x) external view returns (uint256) {
        return this.decode(x);
    }

    // The encoding of x is complete with `words` zero words after the offset of x[0]
    function probe(uint8 words, bool viaReencode) external returns (bool ok, bytes memory out) {
        bytes4 selector = viaReencode ? this.reencode.selector : this.decode.selector;
        bytes memory data = abi.encodePacked(selector, uint256(0x20), uint256(1), uint256(0x20));
        for (uint256 i = 0; i < words % 4; i++) {
            data = abi.encodePacked(data, uint256(0));
        }
        (ok, out) = address(this).call(data);
    }
}
