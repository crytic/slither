// A slot written as `keccak256("...")` in a function body folds to a bytes32 constant
// (#1512); writes through it reach reads of the same slot, and only those.

contract FoldedSlot {
    uint256 plain;

    function stamp() external {
        bytes32 slot = keccak256("example.slot");
        assembly {
            sstore(slot, timestamp())
        }
    }

    function readSame() external view returns (uint256 v) {
        bytes32 slot = keccak256("example.slot");
        assembly {
            v := sload(slot)
        }
        uint256 copy = v; //~ depends(contract): copy <- block.timestamp
    }

    function readOther() external view returns (uint256 v) {
        bytes32 slot = keccak256("other.slot");
        assembly {
            v := sload(slot)
        }
        uint256 copy = v; //~ !depends(contract): copy <- block.timestamp
    }

    function readPlain() external view returns (uint256 p) {
        p = plain; //~ !depends(contract): p <- block.timestamp
    }
}
