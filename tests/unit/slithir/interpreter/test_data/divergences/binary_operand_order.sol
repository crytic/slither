// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.0;

// `step(trace) + (trace * trace)` where step writes trace: solc's legacy code generator evaluates
// the right operand first (it reads trace before step writes it), via-IR the left one. SlithIR
// evaluated left to right in both pipelines; it now follows the unit's pipeline (differential
// fuzzer, seed 249).
contract FuzzBase {
    uint64 public baseCount;

    function step(uint256 x) internal virtual returns (uint256) {
        baseCount += 1;
        return x ^ 0x55;
    }
}

contract BinaryOperandOrder is FuzzBase {
    struct Q {
        uint256 m0;
    }

    uint256 public trace;
    Q public q2;

    function step(uint256 x) internal override returns (uint256) {
        trace = trace * 3 + 2;
        return super.step(x) + 1;
    }

    function f(uint8 x) external {
        trace = x;
        q2.m0 = step(trace) + (trace * trace);
    }
}
