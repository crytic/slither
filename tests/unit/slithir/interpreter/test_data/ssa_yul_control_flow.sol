// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// Yul control flow for the SSA verifier (the interpreter does not run inline assembly)

contract Assembly {
    uint256 public stored;

    // inlineAssembly/for_loop_break.sol, for_loop_continue.sol, leave.sol, inline_assembly_switch.sol
    function yul(uint256 n) external returns (uint256 r) {
        assembly {
            function f(x) -> y {
                for {} 1 {} {
                    if eq(x, 1) { leave }
                    y := add(y, 1)
                    if gt(y, x) { break }
                }
                y := add(y, 7)
            }
            n := mod(n, 12)
            for { let i := 0 } lt(i, n) { i := add(i, 1) } {
                if eq(mod(i, 3), 1) { continue }
                if eq(i, 8) { break }
                r := add(r, i)
            }
            switch mod(n, 3)
            case 0 { r := add(r, 100) }
            case 1 { r := add(r, f(n)) }
            default { sstore(stored.slot, add(sload(stored.slot), r)) }
        }
        stored += 1;
    }
}
