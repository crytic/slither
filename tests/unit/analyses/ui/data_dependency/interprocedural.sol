//@ revisions: solc4 solc5 solc8
//@[solc4] solc: 0.4.24
//@[solc5] solc: 0.5.17
// Context-sensitive data dependency through internal calls (crytic/slither#1742).

contract SharedCallee {
    uint a;
    uint b;

    function f(uint x) internal returns (uint) {
        return x; //~ depends: x <- test1.paramA, test2.paramB
    }

    // Callers of a shared function do not merge
    function test1(uint paramA) public {
        a = f(paramA); //~ depends(contract): a <- paramA
        //~| !depends(contract): a <- test2.paramB
        //~| depends: a <- paramA
    }

    function test2(uint paramB) public {
        b = f(paramB); //~ depends(contract): b <- paramB
        //~| !depends(contract): b <- test1.paramA
    }
}

contract Nested {
    uint a;
    uint b;

    function id(uint v) internal pure returns (uint) { return v; }
    function g(uint w) internal pure returns (uint) { return id(w) + 1; }
    function pair(uint p, uint q) internal pure returns (uint, uint) { return (p, q); }

    function t1(uint x1, uint y1) public {
        a = g(x1); //~ depends: a <- x1
        //~| !depends(contract): a <- t2.x2
        (uint l, uint r) = pair(x1, y1); //~ depends: r <- y1
        //~| !depends: r <- x1
        //~| depends: l <- x1
        //~| !depends: l <- y1
        // Inter-transactional: b reads a, which t1 writes from x1
        b = r; //~ depends(contract): b <- x1, t2.x2
    }

    function t2(uint x2) public { b = g(x2) + a; }
}

contract Recursion {
    uint c;

    function even(uint n, uint v) internal returns (uint) { if (n == 0) return v; return odd(n - 1, v); }
    function odd(uint n, uint w) internal returns (uint) { if (n == 0) return c; return even(n - 1, w); }

    // Mutual recursion reaches a fixpoint
    function run(uint steps, uint input) public {
        c = even(steps, input); //~ depends: c <- input, steps
        //~| tainted(contract): c
    }

    function other(uint unrelated) public {
        c = c + 1; //~ !depends(contract): c <- unrelated
    }
}

contract Unnamed {
    uint stored;

    function pick(uint, uint second) internal pure returns (uint) { return second; }

    function run(uint a, uint b) public {
        stored = pick(a, b); //~ depends(contract): stored <- b
        //~| !depends(contract): stored <- a
    }
}

contract ReassignedParameter {
    struct S { uint x; }
    uint out;

    function h(S memory p) internal pure returns (uint r) { r = p.x; p = S(0); }

    // Reading through a memory parameter that the callee later reassigns
    function run(uint a) public {
        S memory s = S(a);
        out = h(s); //~ depends: out <- a
        //~| depends(contract): out <- a
    }
}

// crytic/slither#1502: a named and an unnamed return give the caller the same dependencies
contract ReturnShapes {
    uint256 varAmount;

    function direct(uint256 amount) internal view returns (uint256) {
        uint256 _amount = varAmount + amount;
        return _amount;
    }

    function named(uint256 amount) internal view returns (uint256 _amount) {
        _amount = varAmount + amount;
    }

    function test(uint256 x) external view returns (uint256) {
        uint256 a = direct(x); //~ depends: a <- x, varAmount
        uint256 b = named(x); //~ depends: b <- x, varAmount
        return a + b;
    }
}
