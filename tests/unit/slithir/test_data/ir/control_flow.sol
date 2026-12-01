// test_right_operand_is_only_evaluated_when_needed: `i < n && a[i] == 7` must not index `a` (and revert) when `i >= n`.
contract RightOperandIsOnlyEvaluatedWhenNeeded {
    uint256[] values;
    uint256 calls;
    function bump() internal returns (bool) { calls += 1; return true; }
    function guarded(uint256 i) external view returns (bool) {
        return i < values.length && values[i] == 7;
    }
    function effect(bool c) external returns (bool) { return c || bump(); }
    function pure_operands(bool a, uint256 x, uint256 y) external pure returns (bool) {
        return a && x < y;
    }
}

// test_ternary_in_branch_condition_keeps_the_branch: The value of `(c ? a : b) == x` must still decide which branch runs.
contract TernaryInBranchConditionKeepsTheBranch {
    function f(bool c, uint256 a, uint256 b, uint256 x) external pure returns (uint256 r) {
        if ((c ? a : b) == x) {
            r = 1;
        }
        while ((c ? a : b) > r) {
            r += 1;
        }
    }
}

// test_ternary_in_try_call_keeps_the_catch_clauses
contract TernaryInTryCallKeepsTheCatchClauses {
    function ext(uint256 x) external pure returns (uint256) { return x; }
    function f(bool c, uint256 a) external returns (uint256 r) {
        try this.ext(c ? a : 1) returns (uint256 v) { r = v; } catch { r = 7; }
    }
}

// test_several_ternaries_in_one_expression
contract SeveralTernariesInOneExpression {
    function f(bool c, bool d, uint8 a, uint8 b) external pure returns (uint256) {
        uint256 v = (c ? 1 : 2) * 10 + (d ? a : b);
        return v;
    }
}

// crytic/slither#1631: an empty true block keeps the true successor first
contract EmptyTrueBranch {
    uint256 w;
    function f(uint256 a, uint256 b) external {
        if (a > b) {} else w = a;
    }
}
