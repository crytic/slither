// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// type(I).interfaceId covers the functions I declares, not the ones it inherits (solc
// semantic test interfaceID/interfaces.sol)
interface Base {
    function hello() external pure;
}

interface Derived is Base {
    function other() external pure;
}

contract InheritedInterfaceId {
    function f() external pure returns (bytes4, bytes4) {
        return (type(Base).interfaceId, type(Derived).interfaceId);
    }
}
