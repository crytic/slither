// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format: in Yul, `break` leaves the loop,
// `continue` runs the post block, `leave` returns from the Yul function, and the body of a for
// loop is the true branch of its condition. Slither linked them all to the next statement
contract C {
    function loop(uint256 n) public pure returns (uint256 r) {
        assembly {
            for { let i := 0 } lt(i, n) { i := add(i, 1) } {
                if eq(i, 2) { continue }
                if eq(i, 5) { break }
                r := add(r, i)
            }
        }
    }

    function leaves(uint256 x) public pure returns (uint256 r) {
        assembly {
            function f(v) -> w {
                w := 1
                if v { leave }
                w := 2
            }
            r := f(x)
        }
    }

    function nested(uint256 n) public pure returns (uint256 r) {
        assembly {
            for { let i := 0 } lt(i, n) { i := add(i, 1) } {
                for { let j := 0 } 1 { j := add(j, 1) } {
                    if eq(j, i) { break }
                    r := add(r, 1)
                }
            }
        }
    }

    function cases(uint256 x) public pure returns (uint256 r) {
        assembly {
            switch x
            case 0 { r := 10 }
            case 1 { r := 11 }
            default { r := 12 }
        }
    }
}
// ----
// loop(uint256): 4 -> 4
// loop(uint256): 9 -> 8
// leaves(uint256): 1 -> 1
// leaves(uint256): 0 -> 2
// nested(uint256): 4 -> 6
// cases(uint256): 0 -> 10
// cases(uint256): 1 -> 11
// cases(uint256): 7 -> 12
