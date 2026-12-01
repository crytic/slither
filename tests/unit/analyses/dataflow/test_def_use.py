"""Definitions and uses of SSA values (crytic/slither#2563)."""

from slither.core.declarations import Function
from slither.core.variables.variable import Variable
from slither.slithir.operations import Assignment, Binary, Index, InternalCall, Return
from slither.slithir.operations.ssa_result import ResultKind, SSAResult
from slither.slithir.utils.ssa_form import BlockParameter, ssa_sequence
from slither.slithir.variables import ReferenceVariable

SOURCE = """
contract C {
    uint256 total;
    uint256[] values;
    function _bump() internal { total += 1; }
    function f(uint256 x, bool up) external returns (uint256) {
        uint256 y = x;
        if (up) { y = x + 1; }
        values[0] = y;
        _bump();
        return y + total;
    }
}
"""


def _function(slither, signature: str) -> Function:
    return slither.get_contract_from_name("C")[0].get_function_from_signature(signature)


def _ssa_values(function: Function) -> list[Variable]:
    values = []
    for node in function.nodes:
        for step in ssa_sequence(node, function.ssa_links):
            lvalue = getattr(step, "lvalue", None)
            if isinstance(lvalue, Variable) and lvalue not in values:
                values.append(lvalue)
    return values


def test_every_ssa_value_has_its_definition(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        f = _function(slither, "f(uint256,bool)")
        for value in _ssa_values(f):
            step = f.ssa_definition(value)
            assert step is not None and getattr(step, "lvalue", None) is value, value
        kinds = {type(f.ssa_definition(value)) for value in _ssa_values(f)}
        assert {BlockParameter, SSAResult, Assignment, Binary, Index} <= kinds
        x = f.parameters[0]
        assert f.ssa_definition(x) is None


def test_entry_merge_and_call_result_definitions(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        f = _function(slither, "f(uint256,bool)")
        x, _ = f.parameters
        y = next(v for v in f.local_variables if v.name == "y")
        [x_entry] = [v for v in _ssa_values(f) if getattr(v, "non_ssa_version", None) is x]
        entry = f.ssa_definition(x_entry)
        assert isinstance(entry, BlockParameter) and entry.is_entry
        merges = [
            f.ssa_definition(v)
            for v in _ssa_values(f)
            if getattr(v, "non_ssa_version", None) is y
            and isinstance(f.ssa_definition(v), BlockParameter)
        ]
        assert len(merges) == 1 and len(merges[0].read) == 2
        # The new version of total that _bump() may write is a result of the call
        results = [
            f.ssa_definition(v)
            for v in _ssa_values(f)
            if str(getattr(v, "non_ssa_version", "")) == "total"
            and isinstance(f.ssa_definition(v), SSAResult)
        ]
        assert results and all(
            r.kind is ResultKind.STATE and isinstance(r.operation, InternalCall) for r in results
        )


def test_uses_in_execution_order(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        f = _function(slither, "f(uint256,bool)")
        x = f.parameters[0]
        [x_entry] = [v for v in _ssa_values(f) if getattr(v, "non_ssa_version", None) is x]
        uses = f.ssa_uses(x_entry)
        # y = x, then x + 1
        assert [type(step) for step in uses] == [Assignment, Binary]
        # The value returned depends on the last versions of y and total
        [ret] = [step for node in f.nodes for step in node.irs_ssa if isinstance(step, Return)]
        [returned] = ret.values
        assert isinstance(returned, Variable)
        definition = f.ssa_definition(returned)
        assert isinstance(definition, Binary)
        operands = [operand for operand in definition.read if isinstance(operand, Variable)]
        assert operands
        assert all(definition in f.ssa_uses(operand) for operand in operands)


def test_write_through_a_reference_is_a_use(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        f = _function(slither, "f(uint256,bool)")
        [ref] = [v for v in _ssa_values(f) if isinstance(v, ReferenceVariable)]
        assert isinstance(f.ssa_definition(ref), Index)
        assert any(isinstance(step, Assignment) for step in f.ssa_uses(ref))


def test_definitions_of_a_variable(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        f = _function(slither, "f(uint256,bool)")
        y = next(v for v in f.local_variables if v.name == "y")
        # y = x and y = x + 1 (whose value is a temporary): no merge
        steps = f.ssa_definitions(y)
        assert [type(step) for step in steps] == [Assignment, Assignment]
        bump = _function(slither, "_bump()")
        total = slither.get_contract_from_name("C")[0].get_state_variable_from_name("total")
        assert [type(step) for step in bump.ssa_definitions(total)] == [Binary]
