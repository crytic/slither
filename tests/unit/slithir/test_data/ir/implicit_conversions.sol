// solc 0.8.28
pragma solidity ^0.8.0;

contract Base {}

contract Derived is Base {}

contract Created {
    constructor(uint256 a) {}
}

library L {
    function id(uint256 a) internal pure returns (uint256) {
        return a;
    }
}

contract C {
    using L for uint256;

    enum E { A, B }
    type U is uint64;
    struct S {
        uint256 a;
        int256 b;
    }

    uint256 s;
    int256 si;
    bytes32 b32;
    mapping(uint256 => uint256) m;
    mapping(bytes32 => uint256) mb;
    uint256[] arr;

    function g(uint256 a, int256 b) public pure returns (uint256) {
        return a + uint256(b);
    }

    function assignments(uint8 x, int8 y, bytes4 z) public returns (uint256 a) {
        a = x;
        si = y;
        b32 = z;
        uint16 lit = 5;
        bytes32 h = "abc";
        uint8 folded = 1 + 2;
        s = lit + uint256(h) + folded;
        a += x;
    }

    function binaries(uint8 x, uint256 a) public pure returns (uint256 r, bool c, uint8 p) {
        r = x + a;
        c = x < 512;
        p = x * 3;
        r = r + (a << x) + a ** x;
    }

    function calls(uint8 x, int8 y) public returns (uint256) {
        g(x, y);
        this.g(x, y);
        S memory st = S(x, y);
        new Created(x);
        return uint256(x).id() + st.a;
    }

    function storageAccess(uint8 x, bytes4 k) public {
        m[x] = x;
        mb[k] = 1;
        arr.push(x);
        arr[x] = 2;
    }

    function returns8(uint8 x) public pure returns (uint256) {
        return x;
    }

    function returnsTuple(uint8 x, int8 y) public pure returns (uint256, int256) {
        return (x, y);
    }

    function upcast(Derived d) public pure returns (Base) {
        Base b = d;
        return b;
    }

    function userTypes(uint64 v) public pure returns (U, E) {
        U u = U.wrap(v);
        E e = E.B;
        return (u, e);
    }

    function inAssembly(uint8 v, uint256 w) public pure returns (uint256 r) {
        assembly {
            r := add(v, w)
        }
    }
}

// test_string_literal_to_fixed_bytes_keeps_its_bytes: A string literal of digits is text, not the number it spells
contract StringLiteralToFixedBytesKeepsItsBytes {
    mapping(bytes4 => uint256) m;
    function f() external returns (bytes4 digits, bytes4 short) {
        digits = "1234";
        short = "ab";
        m["12"] = 1;
    }
}
