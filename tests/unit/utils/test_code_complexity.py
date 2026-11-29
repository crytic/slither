"""Cyclomatic complexity counts the decisions of the source-level control flow."""

from slither.utils.code_complexity import compute_cyclomatic_complexity

SHORT_CIRCUITS = """
pragma solidity 0.8.30;
contract C {
    uint[] arr;
    function h(uint x) internal returns (bool) { return x > 1; }
    function pureIf(uint x, uint y) external returns (uint) {
        if (x > 0 && y > 0 || x == y) return 1;
        return 0;
    }
    function effectIf(uint x) external returns (uint) {
        if (x > 0 && h(x) || h(x + 1)) return 1;
        return 0;
    }
    function effectReturn(uint x) external returns (bool) {
        return x > 0 && h(x);
    }
    function effectAssign(uint x) external returns (bool r) {
        r = x == 0 || arr[x] == 1;
        require(x > 2 && h(x));
    }
    function effectLoop(uint x) external {
        while (x > 0 && h(x)) { x--; }
    }
    function emptyIf(uint x) external {
        if (x > 0 && h(x)) {}
    }
    function userTernary(uint x) external returns (uint) {
        return x > 0 ? 1 : 2;
    }
    function valueTernary(uint x) external returns (uint) {
        uint y = x > 0 ? 1 : 2;
        return y;
    }
    function conditionTernary(uint x) external returns (uint) {
        if (x > 0 ? x > 1 : h(x)) return 1;
        return 0;
    }
}
"""

# The complexity computed on master, where && and || did not branch in the CFG
MASTER_COMPLEXITY = {
    "pureIf": 1,
    "effectIf": 1,
    "effectReturn": 1,
    "effectAssign": 1,
    "effectLoop": 2,
    "emptyIf": 2,
    "userTernary": 1,
    # master split the statement on a conditional: one decision, two for a branching condition
    "valueTernary": 2,
    "conditionTernary": 3,
}


def test_short_circuit_lowering_adds_no_decision(slither_from_solidity_source) -> None:
    """`a && f()` is lowered to branches so that f() runs only when a holds; the nodes
    lowered from one statement count as that statement, pure operands or not"""
    with slither_from_solidity_source(SHORT_CIRCUITS, "0.8.30") as slither:
        contract = slither.get_contract_from_name("C")[0]
        complexity = {
            name: compute_cyclomatic_complexity(contract.get_function_from_signature(sig))
            for name, sig in [
                ("pureIf", "pureIf(uint256,uint256)"),
                ("effectIf", "effectIf(uint256)"),
                ("effectReturn", "effectReturn(uint256)"),
                ("effectAssign", "effectAssign(uint256)"),
                ("effectLoop", "effectLoop(uint256)"),
                ("emptyIf", "emptyIf(uint256)"),
                ("userTernary", "userTernary(uint256)"),
                ("valueTernary", "valueTernary(uint256)"),
                ("conditionTernary", "conditionTernary(uint256)"),
            ]
        }
    assert complexity == MASTER_COMPLEXITY
