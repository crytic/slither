// Memory references through allocation sites: names of one object share its writes,
// distinct allocations and copies (from storage, calldata) do not, and a callee returns
// either its own allocation or the memory it received.
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

contract MemoryAllocations {
    struct S { uint x; uint y; }

    S stored;

    function make(uint v) internal pure returns (S memory s) {
        s.x = v;
    }

    function identity(S memory s) internal pure returns (S memory) {
        return s;
    }

    function returnedAllocation(uint a, uint b) public pure returns (uint r) {
        S memory m = make(a);
        S memory n = m;
        n.y = b;
        r = m.y; //~ depends: r <- b
    }

    function returnedParameter(uint a) public pure returns (uint r) {
        S memory u;
        S memory t = identity(u);
        t.x = a;
        r = u.x; //~ depends: r <- a
    }

    function distinctAllocations(uint a) public pure returns (uint r) {
        S memory u;
        S memory t;
        t.x = a;
        r = u.x; //~ !depends: r <- a
    }

    function copyOfStorage(uint a) public view returns (uint r) {
        S memory m = stored;
        m.x = a;
        r = stored.x; //~ !depends: r <- a
    }

    function copyOfCalldata(S calldata c, uint a) external pure returns (uint r) {
        S memory m = c;
        m.x = a;
        r = c.x; //~ !depends: r <- a
    }

    function arrayLiteral(uint a, uint b) public pure returns (uint r) {
        uint[2] memory x = [a, 1];
        uint[2] memory y = x;
        y[1] = b;
        r = x[1]; //~ depends: r <- b
    }

    function newArray(uint a) public pure returns (uint r) {
        uint[] memory x = new uint[](2);
        uint[] memory y = x;
        y[0] = a;
        r = x[0]; //~ depends: r <- a
    }

    function decoded(bytes memory data, uint a) public pure returns (uint r) {
        uint[] memory xs = abi.decode(data, (uint[]));
        uint[] memory ys = xs;
        ys[0] = a;
        r = xs[0]; //~ depends: r <- a
    }
}
