// Inline assembly assigning a pointer's slot: a constant slot is the state variable stored
// there, an alias of another variable's slot is that variable, and any other slot is
// unknown storage, which may hold any state variable.
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

contract AssemblySlots {
    struct S {
        uint256 a;
    }

    uint256 counter;
    S data;

    function constantSlot() external { //~ writes: counter
        S storage p;
        assembly {
            p.slot := 0
        }
        p.a = 1; //~ points-to: p -> counter
    }

    function aliasSlot() external { //~ writes: data
        S storage p;
        assembly {
            p.slot := data.slot
        }
        p.a = 2; //~ points-to: p -> data
    }

    // An unknown slot may hold any state variable: the write may modify each of them
    function computedSlot(uint256 k) external { //~ writes: counter, data
        S storage p;
        assembly {
            p.slot := k
        }
        p.a = 3; //~ points-to: p ->
    }
}
