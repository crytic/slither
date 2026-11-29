// Writes through storage pointers that calls return: SSA gives a new version to each state
// variable the pointer may refer to, as the pre-SSA storage targets find them
library Slots {
    struct AddressSlot {
        address value;
    }

    // OpenZeppelin's StorageSlot: the slot comes from the caller
    function at(bytes32 slot) internal pure returns (AddressSlot storage r) {
        assembly {
            r.slot := slot
        }
    }
}

contract StorageAliases {
    struct S {
        uint256 v;
    }

    S first;
    S second;
    address owner;
    bytes32 constant OWNER_SLOT = bytes32(uint256(2));

    function pair() internal view returns (S storage, S storage) {
        return (first, second);
    }

    function pick(bool c) internal view returns (S storage) {
        return c ? first : second;
    }

    function unpacked() external {
        (, S storage y) = pair();
        y.v = 1;
    }

    function returned(bool c) external {
        pick(c).v = 2;
    }

    function slotOfConstant(address a) external {
        Slots.at(OWNER_SLOT).value = a;
    }
}
