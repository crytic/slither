// SPDX-License-Identifier: AGPL-3.0
// xfail: interpreter: inline assembly is not interpreted
// Before the EVM version that introduces a builtin (basefee in london), its name is an ordinary
// Yul identifier, which Slither took for the builtin
// Written for Slither in solc's semantic test format, after solc's semantic test
// inlineAssembly/basefee_berlin_function.sol
contract C {
    function f() public view returns (uint256 ret) {
        assembly {
            let basefee := sload(0)
            ret := add(basefee, 1)
        }
    }

    function g() public pure returns (uint256 ret) {
        assembly {
            function basefee() -> r {
                r := 1000
            }
            ret := basefee()
        }
    }
}
// ====
// EVMVersion: <=berlin
// ----
// f() -> 1
// g() -> 1000
