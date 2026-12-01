// Branch refinement and the facts summaries carry (value_analysis.py): what a helper's or
// a modifier's normal exit implies for its arguments, and what each boolean outcome implies.

contract Refinement {
    modifier nonZero(uint256 a) {
        require(a != 0);
        _;
    }

    function check(address who) internal pure {
        require(who != address(0));
    }

    function isLarge(uint256 v) internal pure returns (bool) {
        return v > 5;
    }

    function viaModifier(uint256 x) external nonZero(x) returns (uint256) {
        return x; //~ value: x != 0
    }

    function viaHelper(address who) external pure returns (address) {
        check(who);
        return who; //~ value: who != 0
    }

    function viaPredicate(uint256 x) external pure returns (uint256) {
        if (isLarge(x)) {
            return x; //~ value: x >= 6
        }
        return x; //~ value: x <= 5
    }

    function branches(uint256 x) external pure returns (uint256) {
        if (x > 100) {
            return x; //~ value: x >= 101
        } else if (x == 0) {
            return x; //~ value: x == 0
        }
        return x; //~ value: x in [1, 100]
    }

    function conjunction(uint256 a, uint256 b) external pure returns (uint256) {
        if (a > 1 && b < 3) {
            return a; //~ value: a >= 2
        }
        return b; //~ !value: b >= 3
    }

    function afterRevert(uint256 x) external pure returns (uint256 r) {
        if (x == 1) {
            revert();
        }
        r = x; //~ !value: x == 1
    }

    function boundedLoop() external pure returns (uint256) {
        uint256 i = 0;
        while (i < 10) {
            i = i + 1; //~ value: i in [0, 9]
        }
        return i; //~ value: i >= 10
    }
}

// An account with code is not the zero address
contract CodeSize {
    function codeLength(address a) external view returns (address) {
        if (a.code.length == 0) revert();
        return a; //~ value: a != 0
    }

    function extcodesize(address a) external view returns (address) {
        uint256 size;
        assembly {
            size := extcodesize(a)
        }
        require(size > 0);
        return a; //~ value: a != 0
    }

    function noCheck(address a) external view returns (uint256) {
        uint256 size = a.code.length;
        return uint160(a) + size; //~ !value: a != 0
    }
}

interface ITarget {
    function f() external;
}

// A high-level call reverts on an account without code: past it, the target is non-zero
contract HighLevelCalls {
    function called(ITarget t) external returns (ITarget) {
        t.f();
        return t; //~ value: t != 0
    }

    // a failure in try is caught
    function tried(ITarget t) external returns (ITarget) {
        try t.f() {} catch {}
        return t; //~ !value: t != 0
    }
}
