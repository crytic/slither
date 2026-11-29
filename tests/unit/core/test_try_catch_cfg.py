"""CFG of try/catch statements: the external call is the only point that reaches the catch clauses"""

from functools import cache
from pathlib import Path

import pytest

from slither import Slither
from slither.core.cfg.node import Node, NodeType
from slither.core.cfg.try_catch import TryCatchClauseKind
from slither.core.declarations import Function


TEST_DATA_DIR = Path(__file__).resolve().parents[1] / "slithir" / "test_data" / "ir"


@cache
def _slither(solc_path: str) -> Slither:
    return Slither(Path(TEST_DATA_DIR, "try_catch.sol").as_posix(), solc=solc_path)


@pytest.fixture(name="contract")
def fixture_contract(solc_binary_path):
    return _slither(solc_binary_path("0.8.28")).get_contract_from_name("T")[0]


def _function(contract, name: str) -> Function:
    return next(f for f in contract.functions_declared if f.name == name)


def _nodes(function: Function, node_type: NodeType) -> list[Node]:
    return [n for n in function.nodes if n.type is node_type]


def _reachable(start: Node, stop: Node) -> set[Node]:
    seen: set[Node] = set()
    todo = [start]
    while todo:
        node = todo.pop()
        if node in seen or node is stop:
            continue
        seen.add(node)
        todo += node.sons
    return seen


def test_try_node_branches_only_to_clauses(contract) -> None:
    function = _function(contract, "clauses")
    [try_node] = _nodes(function, NodeType.TRY)
    [end_try] = _nodes(function, NodeType.ENDTRY)

    assert [son.type for son in try_node.sons] == [
        NodeType.CATCH_NORMAL,
        NodeType.CATCH_ERROR,
        NodeType.CATCH_ERROR,
        NodeType.CATCH_ERROR,
    ]
    assert try_node.son_try_success is try_node.sons[0]
    assert try_node.sons_try_catch == try_node.sons[1:]
    # No edge skips the clauses
    assert end_try not in try_node.sons
    for clause in try_node.sons:
        assert clause.fathers == [try_node]
        assert end_try in {son for n in _reachable(clause, end_try) for son in n.sons}
    assert len(end_try.fathers) == 4
    assert [str(son.expression) for son in end_try.sons] == ["r += 1"]


def test_clause_kinds_and_parameters(contract) -> None:
    [try_node] = _nodes(_function(contract, "clauses"), NodeType.TRY)
    clauses = [son.try_catch_clause for son in try_node.sons]
    assert [c.kind for c in clauses if c] == [
        TryCatchClauseKind.SUCCESS,
        TryCatchClauseKind.ERROR,
        TryCatchClauseKind.PANIC,
        TryCatchClauseKind.ANY,
    ]
    names = [[p.name if p else None for p in c.parameters] for c in clauses if c]
    assert names == [["a", "b"], ["reason"], ["code"], ["data"]]
    assert [c.is_exceptional for c in clauses if c] == [False, True, True, True]

    [bare_try] = _nodes(_function(contract, "bare"), NodeType.TRY)
    bare_catch = bare_try.sons_try_catch[0].try_catch_clause
    assert bare_catch is not None
    assert bare_catch.kind is TryCatchClauseKind.ANY
    assert bare_catch.parameters == ()


def test_try_node_holds_only_the_call(contract) -> None:
    function = _function(contract, "clauses")
    [try_node] = _nodes(function, NodeType.TRY)
    assert str(try_node.expression) == "i.f(3)"
    assert try_node.local_variables_written == []
    [success] = _nodes(function, NodeType.CATCH_NORMAL)
    assert {v.name for v in success.local_variables_written} == {"a", "b"}
    writers = [n for n in function.nodes if any(v.name == "a" for v in n.local_variables_written)]
    assert writers == [success]


def test_dominators(contract) -> None:
    function = _function(contract, "clauses")
    [try_node] = _nodes(function, NodeType.TRY)
    [end_try] = _nodes(function, NodeType.ENDTRY)
    success = try_node.son_try_success
    assert success is not None
    for clause in try_node.sons:
        assert clause.immediate_dominator is try_node
    # The definition of the returns(...) variables does not dominate the catch clauses
    for catch in try_node.sons_try_catch:
        assert success not in catch.dominators
        assert catch not in end_try.dominators
    assert end_try.immediate_dominator is try_node
    for clause in try_node.sons:
        assert clause.dominance_frontier == {end_try}


def test_contract_creation(contract) -> None:
    function = _function(contract, "creation")
    [try_node] = _nodes(function, NodeType.TRY)
    assert str(try_node.expression).startswith("new D")
    assert [son.type for son in try_node.sons] == [NodeType.CATCH_NORMAL, NodeType.CATCH_ERROR]


def test_nested_try_in_catch(contract) -> None:
    function = _function(contract, "nested")
    outer, inner = sorted(_nodes(function, NodeType.TRY), key=lambda n: n.node_id)
    outer_catch = outer.sons_try_catch[0]
    assert inner in _reachable(outer_catch, inner) or inner in outer_catch.sons
    assert outer_catch in inner.dominators
    assert len(_nodes(function, NodeType.ENDTRY)) == 2


def test_all_clauses_return(contract) -> None:
    function = _function(contract, "allReturn")
    assert _nodes(function, NodeType.ENDTRY) == []
    [try_node] = _nodes(function, NodeType.TRY)
    for clause in try_node.sons:
        assert [son.type for son in clause.sons] == [NodeType.RETURN]


def test_conditional_in_try_call(contract) -> None:
    """A conditional in the try call is computed before the one TRY node, which keeps its
    success and catch clauses"""
    function = _function(contract, "ternary")
    [try_node] = _nodes(function, NodeType.TRY)
    [condition] = _nodes(function, NodeType.IF)
    branches = condition.sons
    assert len(branches) == 2
    [merge] = _nodes(function, NodeType.ENDIF)
    for branch in branches:
        assert [v.name for v in branch.local_variables_written] == ["ternary_0"]
        assert branch.sons == [merge]
    assert merge.sons == [try_node]
    assert "ternary_0" in [v.name for v in try_node.local_variables_read]
    [catch] = _nodes(function, NodeType.CATCH_ERROR)
    [success] = _nodes(function, NodeType.CATCH_NORMAL)
    assert try_node.sons_try_catch == [catch]
    assert try_node.son_try_success is success
    assert [v.name for v in success.local_variables_written] == ["x"]
