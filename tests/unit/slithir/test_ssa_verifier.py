"""Tests for the SlithIR SSA verifier: it accepts well-formed SSA and reports each violation"""

from slither import Slither
from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Function
from slither.slithir.operations import Assignment, Return
from slither.slithir.utils.ssa_verifier import verify_function_ssa
from slither.slithir.utils.utils import RVALUE
from slither.slithir.variables import LocalIRVariable, StateIRVariable, TupleVariable


SOURCE = """
contract C {
    function f(uint n) public returns (uint) {
        uint s = 0;
        for (uint i = 0; i < n; i++) {
            s += i;
        }
        return s;
    }
}
"""


def _function(slither: Slither) -> Function:
    return slither.get_contract_from_name("C")[0].functions[0]


def _node(function: Function, node_type: NodeType) -> Node:
    return next(n for n in function.nodes if n.type == node_type)


def _kinds(function: Function) -> set[str]:
    return {violation.kind for violation in verify_function_ssa(function)}


def _return(function: Function) -> Return:
    return next(ir for n in function.nodes for ir in n.irs_ssa if isinstance(ir, Return))


def _replace_returned_value(function: Function, value: LocalIRVariable) -> None:
    ret = _return(function)
    values: list[RVALUE | TupleVariable | Function | None] = [value]
    replacement = Return(values)
    replacement.set_node(ret.node)
    ret.node.irs_ssa = [replacement if ir is ret else ir for ir in ret.node.irs_ssa]


def _initial_version(function: Function) -> LocalIRVariable:
    """The version of s assigned before the loop"""
    node = _node(function, NodeType.VARIABLE)
    assignment = next(ir for ir in node.irs_ssa if isinstance(ir, Assignment))
    assert isinstance(assignment.lvalue, LocalIRVariable)
    return assignment.lvalue


def test_well_formed_ssa_has_no_violation(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as slither:
        assert verify_function_ssa(_function(slither)) == []


def test_stale_version_is_reported(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as slither:
        f = _function(slither)
        _replace_returned_value(f, _initial_version(f))
        assert _kinds(f) == {"stale-version", "reaching-definitions"}


def test_undefined_version_is_reported(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as slither:
        f = _function(slither)
        [returned] = _return(f).values
        assert isinstance(returned, LocalIRVariable)
        missing = LocalIRVariable(returned)
        missing.index = 99
        _replace_returned_value(f, missing)
        assert _kinds(f) == {"undefined-version", "reaching-definitions"}


def test_multiple_definitions_are_reported(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as slither:
        f = _function(slither)
        node = _node(f, NodeType.VARIABLE)
        assignment = next(ir for ir in node.irs_ssa if isinstance(ir, Assignment))
        node.add_ssa_ir(assignment)
        assert "multiple-definitions" in _kinds(f)


def test_wrong_block_arguments_are_reported(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as slither:
        f = _function(slither)
        header = _node(f, NodeType.IFLOOP)
        entry_side = next(father for father in header.fathers if father.type != NodeType.EXPRESSION)
        args = entry_side.ssa_jump_args(header)
        assert args is not None
        entry_side.set_ssa_jump_args(header, args[:-1])
        assert "block-argument" in _kinds(f)


def test_missing_merge_is_reported(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as slither:
        f = _function(slither)
        end_loop = _node(f, NodeType.ENDLOOP)
        header = _node(f, NodeType.IFLOOP)
        # Read s at the loop exit as if no merge existed at the loop header
        assert end_loop in header.sons
        [s_param] = [p for p in header.ssa_block_params if p.name == "s"]
        header.set_ssa_block_params([p for p in header.ssa_block_params if p is not s_param])
        header.irs_ssa = [ir for ir in header.irs_ssa if getattr(ir, "lvalue", None) is not s_param]
        _replace_returned_value(f, _initial_version(f))
        assert "missing-merge" in _kinds(f)


def test_swapped_block_arguments_are_reported(slither_from_solidity_source) -> None:
    """Each predecessor must pass the versions that reach its own end"""
    with slither_from_solidity_source(SOURCE) as slither:
        f = _function(slither)
        header = _node(f, NodeType.IFLOOP)
        entry_side, latch = header.fathers
        entry_args = entry_side.ssa_jump_args(header)
        latch_args = latch.ssa_jump_args(header)
        assert entry_args is not None and latch_args is not None
        entry_side.set_ssa_jump_args(header, latch_args)
        latch.set_ssa_jump_args(header, entry_args)
        assert _kinds(f) == {"block-argument", "reaching-definitions"}


def test_stale_version_before_call_is_reported(slither_from_solidity_source) -> None:
    """The version a state result updates is the version reaching the call"""
    source = """
    contract C {
        uint s;
        function g() internal { s = 1; }
        function f() public returns (uint) {
            uint before = s;
            s = 2;
            g();
            return s + before;
        }
    }
    """
    with slither_from_solidity_source(source) as slither:
        f = slither.get_contract_from_name("C")[0].get_function_from_signature("f()")
        assert f is not None
        assert verify_function_ssa(f) == []
        result = next(r for n in f.nodes for ir in n.irs_ssa for r in ir.ssa_results)
        entry = f.entry_point
        assert entry is not None
        # The version of s at entry, overwritten before the call
        [at_entry] = [p for p in entry.ssa_block_params if isinstance(p, StateIRVariable)]
        result.previous = at_entry
        assert _kinds(f) == {"stale-version", "reaching-definitions"}


CALL_SOURCE = """
contract C {
    uint s;
    function g() internal { s = 1; }
    function f(uint p) public returns (uint) {
        g();
        return s + p;
    }
}
"""


def test_read_of_a_dropped_state_result_is_reported(slither_from_solidity_source) -> None:
    """A call's state results are definitions: reading one the call no longer defines fails"""
    with slither_from_solidity_source(CALL_SOURCE) as slither:
        f = slither.get_contract_from_name("C")[0].get_function_from_signature("f(uint256)")
        assert f is not None
        assert verify_function_ssa(f) == []
        [call] = [ir for n in f.nodes for ir in n.irs_ssa if ir.ssa_results]
        call.set_ssa_results([])
        assert "undefined-version" in _kinds(f)


def test_parameter_without_entry_parameter_is_reported(slither_from_solidity_source) -> None:
    """The parameters are defined by the entry block, version 0 included (#1102)"""
    with slither_from_solidity_source(CALL_SOURCE) as slither:
        f = slither.get_contract_from_name("C")[0].get_function_from_signature("f(uint256)")
        assert f is not None
        entry = f.entry_point
        assert entry is not None
        params = entry.ssa_block_params
        entry_args = entry.ssa_entry_args or []
        kept = [(p, a) for p, a in zip(params, entry_args, strict=True) if p.name != "p"]
        entry.set_ssa_block_params([p for p, _ in kept])
        entry.set_ssa_entry_args([a for _, a in kept])
        assert "undefined-version" in _kinds(f)
