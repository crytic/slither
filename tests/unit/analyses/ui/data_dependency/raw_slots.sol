// Raw storage slots: a keccak256-computed slot holds no declared variable but may hold the
// elements of a mapping or dynamic array, and a library's raw reads only see the storage of
// the contracts that call it.

contract RawSlots {
    uint256 plain;
    mapping(uint256 => uint256) byKey;
    uint256 constant SEED = 0x1234;

    function stamp() external {
        assembly {
            mstore(0x00, SEED)
            mstore(0x20, caller())
            sstore(keccak256(0x00, 0x40), timestamp())
        }
    }

    function readPlain() external view returns (uint256 p) {
        p = plain; //~ !depends(contract): p <- block.timestamp
    }

    // Sound for a mapping element computed by hand, and for another hashed slot
    function readMapping(uint256 k) external view returns (uint256 m) {
        m = byKey[k]; //~ depends(contract): m <- block.timestamp
    }

    function readRaw(uint256 k) external view returns (uint256 r) {
        r = load(k); //~ depends(contract): r <- block.timestamp
    }

    function load(uint256 k) internal view returns (uint256 v) {
        assembly {
            mstore(0x00, k)
            v := sload(keccak256(0x00, 0x20))
        }
    }
}

// Called by no contract: it runs on no storage RawSlots writes
library Unused {
    function size(uint256 seed) internal view returns (uint256 n) {
        assembly {
            mstore(0x00, seed)
            n := sload(keccak256(0x00, 0x20))
        }
        uint256 copy = n; //~ !depends(contract): copy <- block.timestamp
    }
}

library Used {
    function size(uint256 seed) internal view returns (uint256 n) {
        assembly {
            mstore(0x00, seed)
            n := sload(keccak256(0x00, 0x20))
        }
        uint256 copy = n; //~ depends(contract): copy <- block.timestamp
    }
}

contract User {
    function stamp() external {
        assembly {
            mstore(0x00, caller())
            sstore(keccak256(0x00, 0x20), timestamp())
        }
    }

    function read(uint256 seed) external view returns (uint256) {
        return Used.size(seed);
    }
}

// solady's layout: slots named by constants, and keccak256 slots over seeded scratch memory
contract Seeded {
    uint256 constant OWNER_SLOT = 0xffffffffffffffffffffffffffffffffffffffff74873927;
    uint256 constant HANDOVER_SEED = 0x389a75e1;
    uint256 constant ROLE_SEED = 0x8b78c6d8;

    function requestHandover() external {
        assembly {
            mstore(0x0c, HANDOVER_SEED)
            mstore(0x00, caller())
            sstore(keccak256(0x0c, 0x20), add(timestamp(), 172800))
        }
    }

    function owner() external view returns (uint256 o) {
        assembly {
            o := sload(OWNER_SLOT)
        }
        uint256 copy = o; //~ !depends(contract): copy <- block.timestamp
    }

    // Another seed at the same place: another hash input, so another slot
    function roles(address user) external view returns (uint256 r) {
        assembly {
            mstore(0x0c, ROLE_SEED)
            mstore(0x00, user)
            r := sload(keccak256(0x0c, 0x20))
        }
        uint256 copy = r; //~ !depends(contract): copy <- block.timestamp
    }

    // The same seed: possibly the same slot
    function handoverExpiry(address pending) external view returns (uint256 e) {
        assembly {
            mstore(0x0c, HANDOVER_SEED)
            mstore(0x00, pending)
            e := sload(keccak256(0x0c, 0x20))
        }
        uint256 copy = e; //~ depends(contract): copy <- block.timestamp
    }
}

// An array laid out by hand at a seeded hash: its elements stay in that hash's region
contract HandArray {
    uint256 constant LIST_SEED = 0xee9853bb;
    uint256 constant TIME_SEED = 0x1234abcd;

    function stamp(uint256 i) external {
        assembly {
            mstore(0x00, TIME_SEED)
            sstore(add(keccak256(0x00, 0x20), i), timestamp())
        }
    }

    function element(uint256 i) external view returns (uint256 e) {
        assembly {
            mstore(0x00, LIST_SEED)
            e := sload(add(keccak256(0x00, 0x20), i))
        }
        uint256 copy = e; //~ !depends(contract): copy <- block.timestamp
    }

    function stampedElement(uint256 i) external view returns (uint256 e) {
        assembly {
            mstore(0x00, TIME_SEED)
            e := sload(add(keccak256(0x00, 0x20), i))
        }
        uint256 copy = e; //~ depends(contract): copy <- block.timestamp
    }
}
