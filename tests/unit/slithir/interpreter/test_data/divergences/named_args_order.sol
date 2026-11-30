// SPDX-License-Identifier: AGPL-3.0
pragma solidity 0.8.28;

// crytic/slither#2128: named arguments of events, `new`, external calls, internal calls and
// struct constructors bind to parameters by name; their side effects must run in solc's order
contract Child {
    uint256 public a;
    uint256 public b;

    constructor(uint256 _a, uint256 _b) {
        a = _a;
        b = _b;
    }
}

contract NamedArgsOrder {
    struct S {
        uint256 x;
        uint256 y;
    }

    event E(uint256 x, uint256 y);
    event F(uint256 indexed x, uint256 y, uint256 indexed z);

    uint256 public counter;
    uint256 public trace;

    function bump(uint256 tag) internal returns (uint256) {
        counter += 1;
        trace = trace * 10 + tag;
        return counter;
    }

    function pair(uint256 x, uint256 y) public pure returns (uint256) {
        return x * 100 + y;
    }

    function internalCall() external returns (uint256) {
        return pair({y: bump(1), x: bump(2)});
    }

    function externalCall() external returns (uint256) {
        return this.pair({y: bump(1), x: bump(2)});
    }

    function eventCall() external returns (uint256) {
        emit E({y: bump(1), x: bump(2)});
        return trace;
    }

    function indexedEventCall() external returns (uint256) {
        emit F({z: bump(1), y: bump(2), x: bump(3)});
        return trace;
    }

    function newContract() external returns (uint256) {
        Child c = new Child({_b: bump(1), _a: bump(2)});
        return c.a() * 100 + c.b();
    }

    function structCall() external returns (uint256) {
        S memory s = S({y: bump(1), x: bump(2)});
        return s.x * 100 + s.y;
    }
}
