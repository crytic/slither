// solc 0.8.28
// Conditionals and short circuits in every context (see test_data/control_flow in the interpreter tests)
pragma solidity ^0.8.13;

// Conditionals and short-circuiting operators in every context. `n` counts the evaluations of
// the operands with side effects, `hit(x)` is one, and `10 / x` reverts when x is 0: the right
// operand of && and ||, and the branch of ?: that is not taken, must neither run nor revert.
// Random arguments take both paths (see slither/utils/control_flow_lowering.py).

contract Base {
    uint256 public baseArg;

    constructor(uint256 a) {
        baseArg = a;
    }
}

contract ShortCircuits is Base {
    error Failed(bool value, uint256 count);
    event Seen(bool value, uint256 count);

    uint256 public n;
    uint256[] public list;
    mapping(uint256 => uint256) public map;
    bool public initialized = block.number > 0 || hitView();
    uint256 public initial = block.number == 0 ? 1 : 2;

    constructor() Base(block.number > 0 && block.timestamp > 0 ? 3 : 4) {
        list.push(1);
    }

    function hit(uint256 x) internal returns (bool) {
        n += 1;
        return x % 2 == 0;
    }

    function hitView() internal pure returns (bool) {
        return true;
    }

    function count(uint256 x) internal returns (uint256) {
        n += 1;
        return x;
    }

    modifier guarded(bool ok) {
        require(ok, "guard");
        _;
    }

    // Statements

    function expressionStatement(bool a, uint256 x) external returns (uint256) {
        a && hit(x);
        a || 10 / x > 1;
        return n;
    }

    function assignment(bool a, uint256 x) external returns (bool r, uint256) {
        r = a && 10 / x > 1;
        r = r || hit(x);
        return (r, n);
    }

    function returnValue(bool a, uint256 x) external returns (bool) {
        return a || (hit(x) && 10 / x > 2);
    }

    function requireArgument(bool a, uint256 x) external returns (uint256) {
        require(a || 10 / x > 0, "required");
        assert(!a || hit(x) || true);
        return n;
    }

    function revertArgument(bool a, uint256 x) external {
        if (!a) {
            revert Failed(a || hit(x), n);
        }
    }

    function emitArgument(bool a, uint256 x) external {
        emit Seen(a && hit(x), a ? count(x) : n);
    }

    function declarations(bool a, uint256 x) external returns (uint256, uint256) {
        bool b = a && hit(x);
        (uint256 c, uint256 d) = (b ? count(x) : 0, a || hit(x + 1) ? n : 0);
        return (c, d);
    }

    // Conditions and loops

    function ifCondition(bool a, uint256 x) external returns (uint256) {
        if (a && 10 / x > 1) {
            return 1;
        } else if (!a || hit(x)) {
            return 2;
        }
        return 3;
    }

    function whileCondition(uint256 x) external returns (uint256 i) {
        while (i < 3 && hit(x + i)) {
            i++;
        }
    }

    function forLoop(uint256 x) external returns (uint256 total) {
        for (uint256 i = x > 3 ? 1 : count(0); i < 4 && (i % 2 == 0 || hit(x)); i += x > 1 ? 1 : 2) {
            if (i == 2 && hit(i)) {
                continue;
            }
            total += i;
        }
    }

    function doWhile(uint256 x) external returns (uint256 i) {
        do {
            i++;
            if (i == 1 || hit(x)) {
                continue;
            }
        } while (i < 3 && (x == 0 || 10 / x > 0));
    }

    // Calls, modifiers and try

    function modifierArgument(bool a, uint256 x) external guarded(a || hit(x)) returns (uint256) {
        return n;
    }

    function external_(uint256 x) external pure returns (uint256) {
        return x * 2;
    }

    function tryExpression(bool a, uint256 x) external returns (uint256) {
        try this.external_(a ? count(x) : 10 / x) returns (uint256 v) {
            return v;
        } catch {
            return 0;
        }
    }

    // Nested and chained forms

    function chainedTernary(uint256 x) external returns (uint256) {
        return x == 0 ? count(1) : x == 1 ? count(2) : x % 2 == 0 ? 10 / x : count(4);
    }

    function mixed(bool a, bool b, uint256 x) external returns (bool) {
        return (a && hit(x)) || (b ? hit(x + 1) : 10 / x > 0);
    }

    function inArguments(bool a, uint256 x) external returns (bytes32) {
        return keccak256(abi.encode(a ? count(x) : 0, x > 2 && hit(x), n));
    }

    function inIndex(bool a, uint256 x) external returns (uint256) {
        map[a ? count(x) : n] = n;
        return list[a && hit(x) ? 0 : 0] + map[x];
    }

    function inNew(bool a, uint256 x) external returns (uint256) {
        uint256[] memory values = new uint256[](a ? count(x % 4) : 2);
        return values.length;
    }

    function operandsBefore(bool a, uint256 x) external returns (uint256) {
        return n + (a ? count(x) : n) + n;
    }

    function pureOperands(bool a, bool b, uint256 x) external pure returns (bool) {
        return (a && b) || (x > 2 && !a);
    }
}
