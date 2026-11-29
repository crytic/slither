//@ revisions: evm via-ir
//@[via-ir] compile-flags: --via-ir
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

// Simplified from OpenZeppelin ShortStrings/StorageSlot (crytic/slither#2659)
library StorageSlot {
    struct StringSlot {
        string value;
    }

    function getStringSlot(string storage store) internal pure returns (StringSlot storage r) {
        assembly {
            r.slot := store.slot
        }
    }
}

library ShortStrings {
    function toShortStringWithFallback(string memory value, string storage store)
        internal
        returns (bytes32)
    {
        if (bytes(value).length < 32) {
            return bytes32(uint256(1));
        }
        StorageSlot.getStringSlot(store).value = value;
        return bytes32(0);
    }
}

contract EIP712Like {
    using ShortStrings for string;

    bytes32 private immutable _name;
    string private _nameFallback;

    constructor(string memory name) { //~ writes: _name, _nameFallback
        _name = name.toShortStringWithFallback(_nameFallback);
    }
}
