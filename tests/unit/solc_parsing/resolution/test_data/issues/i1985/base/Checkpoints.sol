// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.19;

library Checkpoints {
    struct Trace { uint48[] keys; }

    function push(Trace storage self, uint48 key) internal {
        self.keys.push(key);
    }

    function latest(Trace storage self) internal view returns (uint48) {
        uint256 n = self.keys.length;
        return n == 0 ? 0 : self.keys[n - 1];
    }
}
