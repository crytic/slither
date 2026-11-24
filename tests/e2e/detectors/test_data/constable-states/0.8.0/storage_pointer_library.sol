// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;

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

library Counters {
    struct Counter {
        uint256 value;
    }

    function increment(Counter storage counter) internal {
        counter.value += 1;
    }

    function current(Counter storage counter) internal view returns (uint256) {
        return counter.value;
    }
}

contract EIP712Like {
    using ShortStrings for string;
    using Counters for Counters.Counter;

    bytes32 private immutable _name;
    // Written in the constructor through a library storage parameter: not constant
    string private _nameFallback;
    // Only read: should be constant
    string private _version = "1";
    Counters.Counter private _nonce;

    constructor(string memory name) {
        _name = name.toShortStringWithFallback(_nameFallback);
    }

    function nameAndVersion() external view returns (bytes32, string memory, string memory) {
        return (_name, _nameFallback, _version);
    }

    function useNonce() external returns (uint256) {
        _nonce.increment();
        return _nonce.current();
    }
}
