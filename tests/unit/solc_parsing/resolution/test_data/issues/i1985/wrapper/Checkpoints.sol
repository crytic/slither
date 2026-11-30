// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.19;

import {Checkpoints as BaseCheckpoints} from "../base/Checkpoints.sol";

// Named like the library it wraps, which it imports under an alias
library Checkpoints {
    using BaseCheckpoints for BaseCheckpoints.Trace;

    struct Trace { BaseCheckpoints.Trace inner; uint256[] values; }

    function push(Trace storage self, uint48 key, uint256 value) internal {
        self.values.push(value);
        self.inner.push(key);
    }

    function latest(Trace storage self) internal view returns (uint48) {
        return self.inner.latest();
    }
}
