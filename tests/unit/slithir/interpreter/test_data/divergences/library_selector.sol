// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// The selector of a library function names a storage pointer `T storage` and a structure or
// an enum by its name (solc semantic tests libraries/library_function_selectors.sol and
// libraries/library_function_selectors_struct.sol)
library L {
    struct S {
        uint256 a;
    }

    enum E { A, B }

    function g(uint256[] storage s) external view returns (uint256) {
        return s.length;
    }

    function h(S storage s, E e) external view returns (uint256) {
        return s.a + uint256(e);
    }

    function k(S memory m) public pure returns (uint256) {
        return m.a;
    }
}

contract LibrarySelector {
    function selectors() external pure returns (bytes4, bytes4, bytes4) {
        return (L.g.selector, L.h.selector, L.k.selector);
    }
}
