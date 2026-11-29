// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format, after solc's semantic test
// operators/userDefined/recursive_operator.sol: a recursion deeper than the EVM allows (1024 stack
// words, 1024 nested message calls) fails the call, and never exhausts the interpreter's own stack.
// The depths are constants: between the depth where the EVM stack overflows (which depends on
// the code solc generates) and 1024, the interpreter still runs the calls
type Uint is uint;
using {countdown as ~} for Uint global;

function countdown(Uint x) pure returns (Uint) {
    if (Uint.unwrap(x) == 0) return x;
    return ~Uint.wrap(Uint.unwrap(x) - 1);
}

contract C {
    function rec(uint n) internal pure returns (uint) {
        if (n == 0) return 0;
        return rec(n - 1) + 1;
    }

    function shallow() public pure returns (uint) {
        return rec(100);
    }

    function deep() public pure returns (uint) {
        return rec(5000);
    }

    function ext(uint n) external view returns (uint) {
        if (n == 0) return 0;
        return this.ext(n - 1) + 1;
    }

    function externalShallow() public view returns (uint) {
        return this.ext(10);
    }

    function externalDeep() public view returns (uint) {
        return this.ext(5000);
    }

    function operatorShallow() public pure returns (Uint) {
        return ~Uint.wrap(50);
    }

    function operatorDeep() public pure returns (Uint) {
        return ~Uint.wrap(99999999999);
    }
}
// ----
// shallow() -> 100
// deep() -> FAILURE
// externalShallow() -> 10
// externalDeep() -> FAILURE
// operatorShallow() -> 0
// operatorDeep() -> FAILURE
