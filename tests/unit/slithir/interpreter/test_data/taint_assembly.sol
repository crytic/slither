// Data flows through inline assembly the data-dependency oracle (test_taint_oracle.py) checks:
// environment builtins, storage and transient words, memory words and slots of variables.
contract AssemblyFlows {
    uint256 public total;
    uint256 public mirrored;

    function sender() public view returns (uint256 who) {
        assembly {
            who := caller()
        }
    }

    function environment() public payable returns (uint256 r) {
        assembly {
            r := add(calldatasize(), callvalue())
        }
    }

    function viaSlot(uint256 a) public {
        assembly {
            sstore(total.slot, add(a, 1))
        }
        mirrored = total;
    }

    function rawSlot(uint256 a) public returns (uint256 r) {
        assembly {
            sstore(0x1234, a)
            r := sload(0x1234)
        }
    }

    function readRaw() public view returns (uint256 r) {
        assembly {
            r := sload(0x1234)
        }
    }

    function transientWord(uint256 a) public returns (uint256 r) {
        assembly {
            tstore(7, a)
            r := tload(7)
        }
    }

    function memoryWord(uint256 a) public pure returns (uint256 r) {
        assembly {
            let p := mload(0x40)
            mstore(p, a)
            r := mload(p)
        }
    }
}

// A raw sstore to the slot of a declared variable writes that variable
contract RawSlotFlows {
    uint256 public x;
    uint256 public copied;

    function overwrite(uint256 v) public {
        assembly {
            sstore(0, v)
        }
        copied = x;
    }

    function read() public view returns (uint256) {
        return x + 1;
    }
}

// The slot of a packed variable holds its neighbours: sstore(a.slot, ...) writes b too, and
// sload(a.slot) reads b
contract PackedWords {
    uint128 public a;
    uint128 public b;

    function setB(uint128 v) public {
        b = v;
    }

    function fold() public {
        assembly {
            sstore(a.slot, shr(128, sload(a.slot)))
        }
    }
}

// `t.slot` of a transient variable is a slot number: sstore and sload use it in storage,
// where p lives
contract TransientSlotNumber {
    uint256 public p;
    uint256 transient t;

    function store(uint256 v) public {
        assembly {
            sstore(t.slot, v)
        }
    }

    function load() public view returns (uint256 r) {
        assembly {
            r := sload(t.slot)
        }
    }

    function readP() public view returns (uint256) {
        return p + 1;
    }
}
