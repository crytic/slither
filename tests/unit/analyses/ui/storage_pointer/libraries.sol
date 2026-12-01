// Storage written through library, free and internal functions: each call site writes
// only the state variable it passes, even when a library is shared by several contracts.
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

library L {
    struct S {
        uint256 a;
        mapping(address => uint256) m;
    }

    function setA(S storage s, uint256 v) internal { //~ writes: A.sa, A.sForward, B.sb
        s.a = v;
    }

    function setAPublic(S storage s, uint256 v) public {
        s.a = v;
    }

    function readA(S storage s) internal view returns (uint256) {
        return s.a;
    }

    function pick(S storage x, S storage y, bool c) internal pure returns (S storage) {
        return c ? x : y;
    }

    function forward(S storage s, uint256 v) internal {
        setA(s, v);
    }
}

struct Counter {
    uint256 n;
}

function increment(Counter storage c) {
    c.n += 1;
}

using {increment} for Counter;

contract A {
    using L for L.S;

    L.S sa;
    L.S sOther;
    L.S sForward;
    Counter counter;

    struct Node {
        uint256 value;
    }

    Node head;
    Node tail;

    modifier touch(L.S storage s) {
        s.a = 1;
        _;
    }

    function viaUsing(uint256 v) external { //~ writes: sa
        sa.setA(v);
    }

    function viaPublic(uint256 v) external { //~ writes: sOther
        sOther.setAPublic(v);
    }

    function viaForward(uint256 v) external { //~ writes: sForward
        sForward.forward(v);
    }

    function viaReturn(bool c) external { //~ writes: sa, sOther
        L.pick(sa, sOther, c).a = 3;
    }

    function readOnly() external view returns (uint256) { //~ writes:
        //~| reads: sa
        return sa.readA();
    }

    function viaFreeFunction() external { //~ writes: counter
        counter.increment();
    }

    function viaModifier() external touch(sOther) {} //~ writes: sOther

    function _pair() internal view returns (Node storage, Node storage) {
        return (head, tail);
    }

    function viaTuple() external { //~ writes: head
        (Node storage x, ) = _pair();
        x.value = 1;
    }

    function _walk(Node storage n, uint256 depth) internal {
        if (depth == 0) {
            n.value = 1;
            return;
        }
        _walk(n, depth - 1);
    }

    function viaRecursion(uint256 depth) external { //~ writes: tail
        _walk(tail, depth);
    }
}

contract B {
    using L for L.S;

    L.S sb;

    function useB(uint256 v) external { //~ writes: sb
        sb.setA(v);
    }
}
