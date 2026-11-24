// SPDX-License-Identifier: MIT
pragma solidity >=0.6.0;

// Base constructor calls that span several nodes (conditional arguments), constructors whose
// body starts with a conditional or a loop, modifiers after base constructor calls, and
// parameterless constructors that give arguments to their own bases.

contract Root {
    uint256 public root;
    uint256 public calls;

    constructor(uint256 r) public {
        root = r;
        calls += 1;
    }

    function bump() internal returns (uint256) {
        calls += 10;
        return calls;
    }
}

contract Middle is Root {
    uint256 public middle;

    constructor(uint256 m) public Root(m > 5 ? m + 1 : bump()) {
        middle = root > 6 ? root * 2 : root + calls;
    }
}

contract Plain is Middle(9) {
    uint256 public plain = 4;
}

contract Small is Middle(1) {}

contract Guarded is Middle {
    uint256 public total;

    modifier counted() {
        total += 100;
        _;
        total += root;
    }

    constructor() public Middle(calls == 0 ? 3 : 8) counted {
        for (uint256 i = 0; i < middle; i++) {
            total += i;
        }
    }
}

contract Inner is Root {
    constructor() public Root(7) {}
}

contract Outer is Inner {
    uint256 public outer;

    constructor() public {
        outer = root + calls;
    }
}
