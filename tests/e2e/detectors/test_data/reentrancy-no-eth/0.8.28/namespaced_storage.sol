// Aave stata-token (ERC-7201 namespaced storage): `assembly { $.slot := LOCATION }` points
// the storage pointer at a fixed slot, not at any storage; claim() reads the rewards
// namespace and writes the counter namespace after the call. bump() reads and writes the
// same field across the call
pragma solidity 0.8.28;

interface IHook {
    function hook() external;
}

contract Namespaced {
    struct Rewards {
        uint256 index;
    }

    struct Counter {
        uint256 claims;
    }

    bytes32 private constant REWARDS = 0x773e532dfede91f04b12a73d3d2acd361424f41f76b4fb79f090161e36b4e000;
    bytes32 private constant COUNTER = 0x5a2fa0f6a1c2bd3f42b5a55e6c3a58bc6c4f0b6f7e2b9b56c5c8a1f9e4d3c200;

    IHook immutable hook;

    constructor(IHook h) {
        hook = h;
    }

    function _rewards() private pure returns (Rewards storage $) {
        assembly {
            $.slot := REWARDS
        }
    }

    function _counter() private pure returns (Counter storage $) {
        assembly {
            $.slot := COUNTER
        }
    }

    function claim() external {
        uint256 index = _rewards().index;
        hook.hook();
        _counter().claims = index;
    }

    function bump() external {
        uint256 index = _rewards().index;
        hook.hook();
        _rewards().index = index + 1;
    }
}
