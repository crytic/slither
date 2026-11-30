// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// via-IR deletes a struct by zeroing the slots it spans, the bits no member uses included; the
// legacy code generator zeroes each member (solc semantic test
// structs/struct_delete_storage_small.sol)
contract StructDeleteWholeSlots {
    struct S {
        uint64 y;
        uint64 z;
    }
    S s;

    function f(uint256 garbage) external returns (uint256 ret) {
        assembly {
            sstore(s.slot, garbage)
        }
        delete s;
        assembly {
            ret := sload(s.slot)
        }
    }
}
