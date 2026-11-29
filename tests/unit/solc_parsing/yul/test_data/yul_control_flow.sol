// SPDX-License-Identifier: AGPL-3.0
pragma solidity ^0.8.0;

contract C {
    uint128 a;
    uint128 b;

    function loop(uint256 n) external pure returns (uint256 r) {
        assembly {
            for { let i := 0 } lt(i, n) { i := add(i, 1) } {
                if eq(i, 2) { continue }
                if eq(i, 5) { break }
                r := add(r, i)
            }
        }
    }

    function leaves(uint256 x) external pure returns (uint256 r) {
        assembly {
            function f(v) -> w {
                w := 1
                if v { leave }
                w := 2
            }
            r := f(x)
        }
    }

    function slots() external view returns (uint256 s, uint256 o, uint256 v) {
        assembly {
            s := b.slot
            o := b.offset
            v := sload(b.slot)
        }
    }
}
