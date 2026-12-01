"""Entry parameters and the state results of calls (crytic/slither#434, #1102, #1683)."""

from slither.core.declarations import Function
from slither.slithir.operations import Binary, InternalCall, LowLevelCall, Operation, ResultKind
from slither.slithir.utils.ssa_form import block_parameters
from slither.slithir.variables import LocalIRVariable, StateIRVariable

INDIRECT = """
contract C {
    int public a;
    function f() public { g(); a += 1; }
    function e() public { a -= 1; }
    function g() public { e(); }
}
"""

RECURSIVE = """
contract C {
    uint a;
    uint b;
    function r(uint n) internal { if (n > 0) { s(n - 1); } else { a = 1; } }
    function s(uint n) internal { r(n); }
    function p() public returns (uint) { r(3); return a + b; }
}
"""

REENTRANT = """
contract C {
    uint a;
    function set(uint v) internal { a = v; }
    function entry(uint v) public { set(v); }
    function call(address t) public returns (uint) { t.call(""); return a; }
}
"""

PARAMETERS = """
contract A {
    function f(int a, int b) public returns (int) { return a + b; }
}
"""


def _function(slither, name: str) -> Function:
    [contract] = slither.get_contract_from_name("C") or slither.get_contract_from_name("A")
    [function] = [f for f in contract.functions if f.name == name]
    return function


def _calls(function: Function, callee: str) -> list[Operation]:
    return [
        ir
        for node in function.nodes
        for ir in node.irs_ssa
        if isinstance(ir, InternalCall) and ir.function is not None and ir.function.name == callee
    ]


def _state_result(ir: Operation, name: str):
    [result] = [r for r in ir.ssa_results if r.kind is ResultKind.STATE and r.lvalue.name == name]
    return result


def _end_versions(function: Function, name: str) -> set[StateIRVariable]:
    return function.get_last_ssa_state_variables_instances()[f"C.{name}"]


def test_indirect_call_defines_what_the_callee_writes(slither_from_solidity_source) -> None:
    """#434: g's call to e defines a, and f's call to g merges g's end version of a"""
    with slither_from_solidity_source(INDIRECT, "0.8.19") as slither:
        f, e, g = (_function(slither, name) for name in ("f", "e", "g"))
        [call_e] = _calls(g, "e")
        in_g = _state_result(call_e, "a")
        assert _end_versions(e, "a") <= set(g.ssa_links.sources(in_g))
        assert _end_versions(g, "a") == {in_g.lvalue}
        [call_g] = _calls(f, "g")
        in_f = _state_result(call_g, "a")
        assert in_g.lvalue in f.ssa_links.sources(in_f)
        # a after the call in f reads the result, not the version before the call
        [add] = [ir for n in f.nodes for ir in n.irs_ssa if isinstance(ir, Binary)]
        assert in_f.lvalue in add.read


def test_recursive_calls_define_what_the_cycle_writes(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(RECURSIVE, "0.8.19") as slither:
        p, r, s = (_function(slither, name) for name in ("p", "r", "s"))
        [call_r] = _calls(p, "r")
        assert [v.name for v in call_r.state_results] == ["a"]
        [call_s] = _calls(r, "s")
        assert [v.name for v in call_s.state_results] == ["a"]
        [call_r_in_s] = _calls(s, "r")
        assert _end_versions(s, "a") == set(call_r_in_s.state_results)


def test_state_across_transactions(slither_from_solidity_source) -> None:
    """#1102 (c): a public function's entry merges the initial version and every function's
    end versions; a call that may reenter merges the end versions of every function."""
    with slither_from_solidity_source(REENTRANT, "0.8.19") as slither:
        call = _function(slither, "call")
        [contract] = slither.get_contract_from_name("C")
        ends: set[StateIRVariable] = set()
        for function in contract.functions:
            ends |= function.get_last_ssa_state_variables_instances().get("C.a", set())
        assert any(v in ends for v in _end_versions(_function(slither, "set"), "a"))
        entry = call.entry_point
        assert entry is not None
        links = call.ssa_links
        [state_param] = [p for p in block_parameters(entry, links) if p.lvalue.name == "a"]
        initial = [v for v in state_param.read if isinstance(v, StateIRVariable) and v.index == 0]
        assert len(initial) == 1
        assert ends <= set(state_param.read)
        [low_level] = [ir for n in call.nodes for ir in n.irs_ssa if isinstance(ir, LowLevelCall)]
        result = _state_result(low_level, "a")
        assert ends <= set(links.read(result))


def test_parameters_are_version_zero_entry_parameters(slither_from_solidity_source) -> None:
    """#1683: a parameter without internal caller is read at version 0, its entry parameter"""
    with slither_from_solidity_source(PARAMETERS, "0.8.19") as slither:
        f = _function(slither, "f")
        entry = f.entry_point
        assert entry is not None
        assert entry.ssa_block_params == f.parameters_ssa
        assert [(p.name, p.index) for p in f.parameters_ssa] == [("a", 0), ("b", 0)]
        reads = {
            (v.name, v.index)
            for n in f.nodes
            for ir in n.irs_ssa
            for v in ir.read
            if isinstance(v, LocalIRVariable)
        }
        assert {("a", 0), ("b", 0)} <= reads
