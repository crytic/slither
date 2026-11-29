// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// `delete p.f` defines a new SSA version of the storage pointer p, which the SSA mode of the
// interpreter left undefined (found by the points-to oracle)
contract DeleteThroughPointer {
    struct S {
        uint128 value;
        uint64 tag;
    }

    S[] nodes;
    uint256 public trace;

    constructor() {
        nodes.push();
    }

    function f(uint256 i, uint128 v) external {
        S storage n = nodes[i % nodes.length];
        n.value = v;
        n.tag = uint64(i);
        delete n.value;
        trace += n.value + n.tag;
    }
}
