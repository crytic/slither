// Interprocedural value-set analysis: constants, intervals and nullness with branch
// refinement, propagated into callees by call-string context.

interface I { function g() external; }

contract V {
    uint stored;
    uint s;
    error Zero();

    function add1(uint x) internal pure returns (uint) { return x + 1; }

    // Constants flow through call contexts
    function constants() public returns (uint) {
        uint a = add1(1);
        uint b = add1(5);
        stored = a; //~ value: a == 2
        return b; //~ value: b == 6
    }

    function dead(uint v) public returns (uint) {
        if (v == 0) { revert(); }
        require(v < 10);
        return v; //~ value: v in [1, 9]
        //~| value: v != 0
    }

    function countdown(uint n) internal returns (uint) {
        if (n == 0) return 0;
        return countdown(n - 1);
    }

    function recursion(uint n) public returns (uint r) {
        r = countdown(n);
        return r; //~ value: r == 0
    }

    function dynamicTypes(bytes memory data, string memory text) public pure returns (uint) {
        bytes memory copy = data;
        string memory label = text;
        uint256 size = copy.length;
        require(size > 0 && bytes(label).length != 0);
        return size; //~ value: size != 0
    }

    // The argument passed on the edge x != 0 is refined there: the join receives it nonzero
    function refinedAtJoin(uint x) public pure returns (uint) {
        uint y = x;
        if (x == 0) { y = 1; }
        return y; //~ value: y != 0
    }

    function catchSeesStateBeforeCall(I i) public returns (uint) {
        s = 7;
        try i.g() { return 0; } catch { return s; } //~ value: s == 7
    }

    // Custom errors, Yul reverts and invalid() end the path
    function customError(uint a) public pure returns (uint) {
        if (a == 0) revert Zero();
        return a; //~ value: a != 0
    }

    function yulRevert(uint a) public pure returns (uint) {
        if (a == 0) { assembly { revert(0, 0) } }
        return a; //~ value: a != 0
    }

    function invalidOpcode(uint a) public pure returns (uint) {
        if (a == 0) { assembly { invalid() } }
        return a; //~ value: a != 0
    }

    // isZero(0) falls through and returns false, so !isZero(x) does not prove x != 0
    function isZero(uint a) internal pure returns (bool) {
        if (a != 0) { return false; }
    }

    function implicitReturn(uint x) public pure returns (uint) {
        if (!isZero(x)) { return x; } //~ !value: x != 0
        return 1;
    }

    // Recursion widened above its fixpoint terminates
    function clamp(uint n) internal pure returns (uint) {
        if (n == 0) return 0;
        uint r = clamp(n - 1);
        if (r >= 5) return 5;
        return r + 1;
    }

    function widenedRecursion(uint n) public pure returns (uint r) {
        r = clamp(n);
        return r; //~ value: r in [0, 5]
    }

    // Widening at the loop head keeps the lower bound
    function loop(uint n) public returns (uint) {
        uint i = 0;
        while (i < n) { i = i + 1; }
        return i; //~ value: i >= 0
    }
}

// Checks in library functions refine the caller's arguments, whether the function is
// inlined (internal) or reached through DELEGATECALL (public), and nested calls compose
library Checks {
    function nonZero(address a) internal pure {
        require(a != address(0));
    }

    function nonZeroNested(address a) internal pure {
        nonZero(a);
    }

    function positive(uint256 v) public pure returns (uint256) {
        require(v > 0);
        return v;
    }
}

contract LibraryCaller {
    using Checks for address;

    function internalHelper(address a) external pure returns (address) {
        Checks.nonZero(a);
        return a; //~ value: a != 0
    }

    function boundHelper(address a) external pure returns (address) {
        a.nonZeroNested();
        return a; //~ value: a != 0
    }

    function publicHelper(uint256 v) external pure returns (uint256) {
        Checks.positive(v);
        return v; //~ value: v >= 1
    }
}
