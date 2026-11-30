// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// Yul functions of the same name in sibling blocks are different functions: both calls went to
// the first one (crytic/slither#2369)
contract YulSiblingBlockFunctions {
    function siblings(uint8 v) external pure returns (uint256 r1, uint256 r2) {
        assembly {
            {
                function samename() -> x {
                    x := 1
                }
                r1 := samename()
            }
            {
                function samename(r) -> y {
                    y := add(r, 10)
                }
                r2 := samename(v)
            }
        }
    }

    function outerFromNestedBlock(uint8 v) external pure returns (uint256 r) {
        assembly {
            {
                function g(a) -> b {
                    b := mul(a, 3)
                }
                r := f(g(v))
            }
            function f(a) -> b {
                b := add(a, 1)
            }
        }
    }
}
