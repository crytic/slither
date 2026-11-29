// Flow- and context-sensitive storage pointers: each write goes through the version of the
// pointer that reaches it, and each call site binds the callee's storage parameters to its
// own arguments.
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

contract FlowSensitivity {
    struct S {
        uint256 x;
        uint256[] items;
    }

    S first;
    S second;
    S third;
    S[] list;
    bytes raw;
    string text;

    function writeBetweenRepoints() external { //~ writes: first, third
        S storage p = first; //~ points-to: p -> first, second, third
        p.x = 1;
        p = second;
        p = third;
        p.x = 2;
    }

    function branchThenRepoint(bool c) external { //~ writes: second, third
        S storage p = first;
        if (c) {
            p = second;
        } else {
            p = third;
        }
        p.x = 3;
    }

    function _pair() internal view returns (S storage, S storage) {
        return (first, second);
    }

    function unpackedPointer() external { //~ writes: second
        (, S storage y) = _pair(); //~ points-to: y -> second
        y.x = 4;
    }

    function pushedReference() external { //~ writes: list
        S storage n = list.push(); //~ points-to: n -> list
        n.x = 5;
    }

    function fieldArray(uint256 v) external { //~ writes: third
        uint256[] storage items = third.items; //~ points-to: items -> third
        items.push(v);
    }

    function _set(S storage s, uint256 v) internal {
        s.x = v;
    }

    function perCallSite() external { //~ writes: first
        _set(first, 1);
    }

    function otherCallSite() external { //~ writes: second
        _set(second, 2);
    }

    function _pick(S storage a, S storage b, bool c) internal pure returns (S storage) {
        return c ? a : b;
    }

    function returnedPointer(bool c) external { //~ writes: second, third
        S storage r = _pick(second, third, c); //~ points-to: r -> second, third
        r.x = 6;
    }

    function convertedBytes() external view returns (uint256) { //~ reads: raw
        //~| writes:
        return bytes(string(raw)).length;
    }
}
