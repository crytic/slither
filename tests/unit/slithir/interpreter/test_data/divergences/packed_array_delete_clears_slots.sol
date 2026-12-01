// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// `delete` of an array of packed value types zeroes its slots whole, bits that assembly set
// included; pop only zeroes the popped element (found by Spec Hunt)
contract PackedArrayDeleteClearsSlots {
    uint8[] dynamicArray;
    uint8[5] fixedArray;
    uint64[3] fixedWide;

    function dirty(uint8 v) external {
        dynamicArray.push(v);
        dynamicArray.push(v);
        fixedArray[1] = v;
        fixedWide[0] = v;
        uint256 data = uint256(keccak256(abi.encode(uint256(0))));
        assembly {
            sstore(data, or(sload(data), shl(200, 0xff)))
            sstore(fixedArray.slot, or(sload(fixedArray.slot), shl(240, 0xab)))
            sstore(fixedWide.slot, or(sload(fixedWide.slot), shl(240, 0xcd)))
        }
    }

    function clearDynamic() external {
        delete dynamicArray;
    }

    function clearFixed() external {
        delete fixedArray;
        delete fixedWide;
    }

    function shrink() external {
        dynamicArray.pop();
    }
}
