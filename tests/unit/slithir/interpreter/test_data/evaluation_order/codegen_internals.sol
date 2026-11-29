// Differences of the code generators below expressions (docs: ir-breaking-changes, "Semantic
// Only Changes" and "Internals"): deleting structs clears padding, cleanup of dirty bits and
// internal function pointers in storage. They show only through inline assembly or raw storage
// of function pointers, which the interpreter does not run: probes only, not part of the
// differential tests. Results observed with solc 0.8.13 to 0.8.39 are in the comments.
pragma solidity >=0.8.13;

contract Padding {
    struct S {
        uint64 y;
        uint64 z;
    }

    S s;
    S[] list;

    // legacy: 0xffffffffffffffffffffffffffffffff00000000000000000000000000000000, via-IR: 0
    function dirtyDelete() public returns (uint r) {
        assembly {
            sstore(s.slot, not(0))
        }
        delete s;
        assembly {
            r := sload(s.slot)
        }
    }

    // legacy: 0xffffffffffffffffffffffffffffffff00000000000000000000000000000000, via-IR: 0
    function dirtyPop() public returns (uint r) {
        list.push(S(1, 2));
        uint slot;
        assembly {
            mstore(0, list.slot)
            slot := keccak256(0, 32)
        }
        uint index = list.length - 1;
        assembly {
            sstore(add(slot, index), not(0))
        }
        list.pop();
        assembly {
            r := sload(add(slot, index))
        }
    }
}

contract Cleanup {
    // bitNot(1): legacy (2**256 - 2, 254), via-IR (254, 254)
    function bitNot(uint8 a) public pure returns (uint r1, uint r2) {
        a = ~a;
        assembly {
            r1 := a
        }
        r2 = a;
    }

    // uncheckedAdd(1): legacy 256, via-IR 0
    function uncheckedAdd(uint8 a) public pure returns (uint r1) {
        unchecked {
            a = a + 255;
        }
        assembly {
            r1 := a
        }
    }

    // shifted(1): 16 in both
    function shifted(uint8 a) public pure returns (uint r1) {
        a = a << 4;
        assembly {
            r1 := a
        }
    }
}

contract Pointers {
    function() internal returns (uint) stored;
    function() internal returns (uint) unset;
    uint public calls;

    function one() internal returns (uint) {
        calls += 1;
        return 1;
    }

    function setPointer() public {
        stored = one;
    }

    function callStored() public returns (uint) {
        return stored();
    }

    function callUnset() public returns (uint) {
        return unset();
    }

    // After setPointer: legacy a code offset of `one` (0.8.28: 367, 229 optimized), via-IR 1 (the
    // ID of `one`; `unset` shares the slot and is 0 in both). callUnset: Panic 0x51 in both.
    function rawUnset() public view returns (uint r) {
        assembly {
            r := sload(unset.slot)
        }
    }
}
