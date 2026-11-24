"""SlithIR and SSA of try/catch: results only on the success edge, revert on the catch edges"""

from functools import cache
from pathlib import Path

import pytest

from slither import Slither
from slither.analyses.data_dependency.data_dependency import is_dependent
from slither.core.cfg.node import Node, NodeType
from slither.core.cfg.try_catch import TryCatchClauseKind
from slither.core.declarations import Contract, Function
from slither.core.variables.local_variable import LocalVariable
from slither.slithir.operations import (
    Assignment,
    Catch,
    HighLevelCall,
    NewContract,
    Operation,
    OperationWithLValue,
    Phi,
    PhiCallback,
    Unpack,
)
from slither.slithir.utils.ssa_verifier import verify_function_ssa
from slither.slithir.utils.try_catch import try_call
from slither.slithir.variables import LocalIRVariable, StateIRVariable

TEST_FILE = (
    Path(__file__).resolve().parents[1] / "core" / "test_data" / "try_catch" / "try_catch.sol"
)


@cache
def _slither(solc_path: str) -> Slither:
    return Slither(TEST_FILE.as_posix(), solc=solc_path)


@pytest.fixture(name="contract")
def fixture_contract(solc_binary_path) -> Contract:
    return _slither(solc_binary_path("0.8.28")).get_contract_from_name("T")[0]


def _function(contract: Contract, name: str) -> Function:
    return next(f for f in contract.functions_declared if f.name == name)


def _node(function: Function, node_type: NodeType) -> Node:
    [node] = [n for n in function.nodes if n.type is node_type]
    return node


def _local(function: Function, name: str) -> LocalVariable:
    variable = function.get_local_variable_from_name(name)
    assert variable is not None
    return variable


def _unpacks(irs: list[Operation]) -> list[Unpack]:
    unpacks = [ir for ir in irs if isinstance(ir, Unpack)]
    assert len(unpacks) == len(irs)
    return unpacks


def _catch(irs: list[Operation]) -> Catch:
    [ir] = irs
    assert isinstance(ir, Catch)
    return ir


def _lvalue_index(ir: Operation) -> int:
    assert isinstance(ir, OperationWithLValue)
    lvalue = ir.lvalue
    assert isinstance(lvalue, (LocalIRVariable, StateIRVariable))
    return lvalue.index


def test_success_clause_unpacks_call_result(contract: Contract) -> None:
    function = _function(contract, "clauses")
    try_node = _node(function, NodeType.TRY)
    call = try_call(try_node)
    assert isinstance(call, HighLevelCall)
    assert try_node.irs[-1] is call

    success = try_node.son_try_success
    assert success is not None
    unpacks = _unpacks(success.irs)
    assert [(str(ir.lvalue), ir.index) for ir in unpacks] == [("a", 0), ("b", 1)]
    assert all(ir.tuple is call.lvalue for ir in unpacks)


def test_catch_operations(contract: Contract) -> None:
    try_node = _node(_function(contract, "clauses"), NodeType.TRY)
    catches = [_catch(catch.irs) for catch in try_node.sons_try_catch]
    described = [
        (ir.kind, str(ir.lvalue), str(ir.lvalue.type if ir.lvalue else None)) for ir in catches
    ]
    assert described == [
        (TryCatchClauseKind.ERROR, "reason", "string"),
        (TryCatchClauseKind.PANIC, "code", "uint256"),
        (TryCatchClauseKind.ANY, "data", "bytes"),
    ]
    assert [str(ir) for ir in catches] == [
        "reason(string) = CATCH Error",
        "code(uint256) = CATCH Panic",
        "data(bytes) = CATCH any",
    ]
    assert all(ir.read == [] for ir in catches)

    bare_try = _node(_function(contract, "bare"), NodeType.TRY)
    bare_catch = _catch(bare_try.sons_try_catch[0].irs)
    assert bare_catch.lvalue is None
    assert str(bare_catch) == "CATCH any"


def test_contract_creation_result(contract: Contract) -> None:
    try_node = _node(_function(contract, "creation"), NodeType.TRY)
    call = try_call(try_node)
    assert isinstance(call, NewContract)
    success = try_node.son_try_success
    assert success is not None
    [assignment] = success.irs
    assert isinstance(assignment, Assignment)
    assert str(assignment.lvalue) == "d"
    assert assignment.rvalue is call.lvalue


def test_ssa_success_clause_reads_the_try_result(contract: Contract) -> None:
    function = _function(contract, "clauses")
    try_node = _node(function, NodeType.TRY)
    [call_ssa] = [ir for ir in try_node.irs_ssa if isinstance(ir, HighLevelCall)]
    success = try_node.son_try_success
    assert success is not None
    unpacks = _unpacks(success.irs_ssa)
    assert len(unpacks) == 2
    assert all(ir.tuple is call_ssa.lvalue for ir in unpacks)
    # The catch clauses define their parameter, and nothing else
    for catch in try_node.sons_try_catch:
        assert _lvalue_index(_catch(catch.irs_ssa)) == 1


def test_data_dependency_through_success_edge(contract: Contract) -> None:
    function = _function(contract, "clauses")
    a = _local(function, "a")
    i = _local(function, "i")
    r = _local(function, "r")
    code = _local(function, "code")
    assert is_dependent(a, i, function)
    assert is_dependent(r, a, function)
    assert is_dependent(r, code, function)
    assert not is_dependent(code, i, function)


def _state_versions_read(node: Node) -> list[int]:
    return [
        v.index
        for ir in node.irs_ssa
        for v in ir.read
        if isinstance(v, StateIRVariable) and v.name == "s"
    ]


def test_ssa_catch_sees_state_before_the_call(contract: Contract) -> None:
    function = _function(contract, "stateRead")
    [write] = [n for n in function.nodes if str(n.expression) == "s = 1"]
    [written] = [_lvalue_index(ir) for ir in write.irs_ssa]

    try_node = _node(function, NodeType.TRY)
    [callback] = [ir for ir in try_node.irs_ssa if isinstance(ir, PhiCallback)]
    after_call = _lvalue_index(callback)
    assert after_call != written

    [catch_body] = try_node.sons_try_catch[0].sons
    assert _state_versions_read(catch_body) == [written]

    # After the try statement, s is either the version after the call (success) or the
    # version written before the call (the call reverted): ENDTRY merges both
    endtry = _node(function, NodeType.ENDTRY)
    [merged] = [p for p in endtry.ssa_block_params if p.name == "s"]
    [after] = endtry.sons
    assert _state_versions_read(after) == [merged.index]
    [merge] = [ir for ir in endtry.irs_ssa if isinstance(ir, Phi) and ir.lvalue is merged]
    assert sorted(v.index for v in merge.rvalues) == sorted([after_call, written])


def test_ssa_conditional_try_call_merges_results(contract: Contract) -> None:
    function = _function(contract, "ternary")
    successes = [n for n in function.nodes if n.type is NodeType.CATCH_NORMAL]
    results = {str(ir.lvalue) for n in successes for ir in n.irs_ssa if isinstance(ir, Assignment)}
    assert len(results) == 2
    [join] = successes[0].sons
    assert successes[1].sons == [join]
    [phi] = [ir for ir in join.irs_ssa if isinstance(ir, Phi) and ir.lvalue.name == "x"]
    assert {str(v) for v in phi.rvalues} == results


def test_ssa_of_try_catch_is_well_formed(contract: Contract) -> None:
    violations = [v for f in contract.functions_declared for v in verify_function_ssa(f)]
    assert not violations, "\n".join(str(v) for v in violations)
