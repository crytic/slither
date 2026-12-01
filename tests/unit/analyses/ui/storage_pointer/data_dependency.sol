// Data dependency through storage parameters of library and internal functions.
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

library L {
    struct S {
        uint256 a;
    }

    function setA(S storage s, uint256 v) internal {
        s.a = v;
    }

    function setAPublic(S storage s, uint256 v) public {
        s.a = v;
    }

    function setTwice(S storage s, uint256 v) internal {
        setA(s, v * 2);
    }
}

contract D {
    using L for L.S;

    L.S sLocal;
    L.S sLib;
    L.S sPublic;
    L.S sInternal;
    L.S sNested;
    L.S sUnrelated;

    function viaLocal(uint256 v) external {
        L.S storage p = sLocal;
        p.a = v; //~ depends: sLocal <- v
        //~| depends(contract): sLocal <- v
    }

    function viaLib(uint256 v) external {
        sLib.setA(v + 1); //~ depends: sLib <- v
        //~| depends(contract): sLib <- v
    }

    function viaPublic(uint256 v) external {
        sPublic.setAPublic(v); //~ depends: sPublic <- v
        //~| depends(contract): sPublic <- v
    }

    function _set(L.S storage p, uint256 w) internal {
        p.a = w;
    }

    function viaInternal(uint256 v) external {
        _set(sInternal, v); //~ depends: sInternal <- v
        //~| depends(contract): sInternal <- v
    }

    function viaNested(uint256 v) external {
        sNested.setTwice(v); //~ depends: sNested <- v
        //~| depends(contract): sNested <- v
    }

    function constantOnly(uint256 v) external {
        sUnrelated.setA(1); //~ !depends: sUnrelated <- v
        v;
    }
}
