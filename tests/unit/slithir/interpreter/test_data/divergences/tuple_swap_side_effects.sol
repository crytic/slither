// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.0;

// `(fixedArr[step(85) % 3], trace) = (trace, fixedArr[step(85) % 3])` where step writes trace:
// solc reads `trace` before the calls that follow it (in the values and in the target's index),
// SlithIR read it when storing (differential fuzzer, seed 117, in both pipelines)
contract TupleSwapSideEffects {
    uint256 public trace;
    uint256[3] public fixedArr;

    function step(uint256 x) internal returns (uint256) {
        trace = trace * 3 + 2;
        return x;
    }

    constructor() {
        fixedArr[1] = 7;
        trace = 5;
        (fixedArr[step(85) % 3], trace) = (trace, fixedArr[step(85) % 3]);
    }

    function swap(uint8 x) external {
        trace = x;
        (fixedArr[step(85) % 3], trace) = (trace, fixedArr[step(85) % 3]);
    }

    function store(uint8 x) external {
        trace = x;
        fixedArr[step(x) % 3] = trace;
    }

    function components(uint8 x) external returns (uint256, uint256) {
        trace = x;
        (uint256 a, uint256 b) = (trace, step(1));
        return (a, b);
    }
}
