from pathlib import Path
from slither import Slither
from slither.core.cfg.node import NodeType
from slither.slithir.operations import Assignment, Condition, Unpack
from slither.core.expressions import (
    AssignmentOperation,
    TupleExpression,
    NewElementaryType,
    CallExpression,
)


TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data"


def test_ternary_conversions(solc_binary_path) -> None:
    """This tests that true and false sons define the same number of variables that the father node declares"""
    solc_path = solc_binary_path("0.8.0")
    slither = Slither(Path(TEST_DATA_DIR, "ternary_expressions.sol").as_posix(), solc=solc_path)
    contract = next(c for c in slither.contracts if c.name == "C")
    for function in contract.functions:
        vars_declared = 0
        vars_assigned = 0
        for node in function.nodes:
            if node.type in [NodeType.IF, NodeType.IFLOOP]:
                # Iterate over true and false son
                for inner_node in node.sons:
                    # Count all variables declared
                    expression = inner_node.expression
                    if isinstance(
                        expression, (AssignmentOperation, NewElementaryType, CallExpression)
                    ):
                        var_expr = expression.expression_left
                        # Only tuples declare more than one var
                        if isinstance(var_expr, TupleExpression):
                            for expr in var_expr.expressions:
                                if expr is not None:
                                    vars_declared += 1
                        else:
                            vars_declared += 1

                    for ir in inner_node.irs:
                        # Count all variables defined
                        if isinstance(ir, (Assignment, Unpack)):
                            vars_assigned += 1
        assert vars_declared == vars_assigned and vars_assigned != 0


def test_ternary_tuple(solc_binary_path) -> None:
    """
    Test that in the ternary liftings of an assignment of the form `(z, ) = ...`,
    we obtain `z` from an unpack operation in both lifitings
    """
    solc_path = solc_binary_path("0.8.0")
    slither = Slither(Path(TEST_DATA_DIR, "ternary_expressions.sol").as_posix(), solc=solc_path)
    contract = next(c for c in slither.contracts if c.name == "D")
    fn = next(f for f in contract.functions if f.name == "a")

    if_nodes = [n for n in fn.nodes if n.type == NodeType.IF]
    assert len(if_nodes) == 1

    if_node = if_nodes[0]
    assert isinstance(if_node.son_true.expression, AssignmentOperation)
    assert (
        len([ir for ir in if_node.son_true.all_slithir_operations() if isinstance(ir, Unpack)]) == 1
    )
    assert (
        len([ir for ir in if_node.son_false.all_slithir_operations() if isinstance(ir, Unpack)])
        == 1
    )


def test_ternary_in_branch_condition_keeps_the_branch(slither_from_solidity_source) -> None:
    """The value of `(c ? a : b) == x` must still decide which branch runs."""
    source = """
    contract TernaryCondition {
        function f(bool c, uint256 a, uint256 b, uint256 x) external pure returns (uint256 r) {
            if ((c ? a : b) == x) {
                r = 1;
            }
            while ((c ? a : b) > r) {
                r += 1;
            }
        }
    }
    """
    with slither_from_solidity_source(source) as slither:
        function = slither.get_contract_from_name("TernaryCondition")[0].functions[0]
        for branch_type, operator in ((NodeType.IF, "=="), (NodeType.IFLOOP, ">")):
            branches = [
                n for n in function.nodes if n.type == branch_type and operator in str(n.expression)
            ]
            assert len(branches) == 2
            assert all(isinstance(n.irs[-1], Condition) for n in branches)
            assert branches[0].sons == branches[1].sons
            assert len(branches[0].sons) == 2


def test_ternary_in_try_call_keeps_the_catch_clauses(slither_from_solidity_source) -> None:
    source = """
    contract TernaryTry {
        function ext(uint256 x) external pure returns (uint256) { return x; }
        function f(bool c, uint256 a) external returns (uint256 r) {
            try this.ext(c ? a : 1) returns (uint256 v) { r = v; } catch { r = 7; }
        }
    }
    """
    with slither_from_solidity_source(source) as slither:
        function = slither.get_contract_from_name("TernaryTry")[0].get_function_from_signature(
            "f(bool,uint256)"
        )
        tries = [n for n in function.nodes if n.type == NodeType.TRY]
        assert len(tries) == 2
        # Each try node has its own success clause entry; both share the catch clauses
        assert tries[0].sons_try_catch == tries[1].sons_try_catch
        assert all(son.type == NodeType.CATCH_ERROR for son in tries[0].sons_try_catch)
        successes = [t.son_try_success for t in tries]
        assert successes[0] is not successes[1]
        assert all(s is not None and s.sons == successes[0].sons for s in successes)
        assert function.slithir_ssa_operations
        # The order in which SSA visits the catch clauses and the two try nodes varies between
        # runs; the returned variable must be versioned whichever comes first.
        for _ in range(12):
            Slither(slither.crytic_compile)


SEVERAL_TERNARIES = """
contract T {
    function f(bool c, bool d, uint8 a, uint8 b) external pure returns (uint256) {
        uint256 v = (c ? 1 : 2) * 10 + (d ? a : b);
        return v;
    }
}
"""


def test_several_ternaries_in_one_expression(slither_from_solidity_source) -> None:
    # Each ternary is split on its own condition
    from eth_abi.abi import decode, encode
    from eth_utils.crypto import keccak

    from slither.slithir.interpreter import Interpreter

    with slither_from_solidity_source(SEVERAL_TERNARIES, "0.8.19") as slither:
        contract = slither.get_contract_from_name("T")[0]
        interpreter = Interpreter(contract.compilation_unit)
        interpreter.deploy(contract, 1, 2)
        selector = keccak(text="f(bool,bool,uint8,uint8)")[:4]
        for c, d in [(True, True), (True, False), (False, True), (False, False)]:
            data = selector + encode(["bool", "bool", "uint8", "uint8"], [c, d, 3, 4])
            result = interpreter.transact(1, 2, data)
            expected = (1 if c else 2) * 10 + (3 if d else 4)
            assert decode(["uint256"], result.output) == (expected,), (c, d)
