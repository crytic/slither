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
