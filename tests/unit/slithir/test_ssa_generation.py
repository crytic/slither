"""Properties of the SSA form, checked on the programs of the IR snapshots."""

from collections import defaultdict
from pathlib import Path

import pytest

from slither import Slither
from slither.core.cfg.node import Node
from slither.core.declarations import Function
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations import (
    Index,
    Length,
    Member,
    OperationWithLValue,
)
from slither.slithir.utils.ssa_builder import declaration_resets
from slither.slithir.utils.ssa_form import block_parameters
from slither.slithir.utils.ssa_verifier import verify_function_ssa
from slither.slithir.variables import (
    Constant,
    LocalIRVariable,
    ReferenceVariable,
    ReferenceVariableSSA,
    StateIRVariable,
    TemporaryVariableSSA,
    TupleVariableSSA,
)
from tests.unit.slithir.test_ir_snapshots import PROGRAMS, compile_program


def _is_store(ir: OperationWithLValue) -> bool:
    """Writes through a reference reuse the reference defined by Index/Member/Length"""
    return isinstance(ir.lvalue, ReferenceVariable) and not isinstance(ir, (Index, Member, Length))


def have_ssa_if_ir(function: Function) -> None:
    """Verifies that all nodes in a function that have IR also have SSA IR"""
    for n in function.nodes:
        if n.irs:
            assert n.irs_ssa


def ssa_basic_properties(function: Function) -> None:
    """Verifies that basic properties of ssa holds

    1. Every name is defined only once
    2. A l-value is never index zero - there is always a zero-value available for each var
    3. Every r-value is at least defined at some point
    4. The number of ssa defs is >= the number of assignments to var
    5. Function parameters SSA are stored in function.parameters_ssa
       - if function parameter is_storage it refers to a fake variable
    6. Function returns SSA are stored in function.returns_ssa
        - if function return is_storage it refers to a fake variable
    """
    ssa_lvalues = set()
    ssa_rvalues = set()
    lvalue_assignments: dict[str, int] = {}

    for n in function.nodes:
        for ir in n.irs:
            if isinstance(ir, OperationWithLValue) and ir.lvalue and not _is_store(ir):
                name = ir.lvalue.name
                if name is None:
                    continue
                if name in lvalue_assignments:
                    lvalue_assignments[name] += 1
                else:
                    lvalue_assignments[name] = 1

        for param in n.ssa_block_params:
            assert param not in ssa_lvalues
            # The function's parameters are the entry parameters at version 0
            assert param.index > 0 or param in function.parameters_ssa
            ssa_lvalues.add(param)

        for ssa in n.irs_ssa:
            for result in ssa.ssa_results:
                assert result.lvalue not in ssa_lvalues
                assert result.lvalue.index > 0
                ssa_lvalues.add(result.lvalue)
            if isinstance(ssa, OperationWithLValue) and ssa.lvalue and not _is_store(ssa):
                # 1
                assert ssa.lvalue not in ssa_lvalues
                ssa_lvalues.add(ssa.lvalue)

                # 2 (if Local/State Var)
                ssa_lvalue = ssa.lvalue
                if isinstance(ssa_lvalue, (StateIRVariable, LocalIRVariable)):
                    assert ssa_lvalue.index > 0

            # Contracts (library call destinations) and Solidity variables are not versioned
            for rvalue in filter(
                lambda x: isinstance(x, Variable)
                and not isinstance(x, (StateIRVariable, Constant)),
                ssa.read,
            ):
                ssa_rvalues.add(rvalue)

    # 3
    # Each var can have one non-defined value, the value initially held. Typically,
    # var_0, i_0, state_0 or similar.
    undef_vars = set()
    for rvalue in ssa_rvalues:
        if rvalue not in ssa_lvalues:
            assert isinstance(
                rvalue,
                (LocalIRVariable, ReferenceVariableSSA, TemporaryVariableSSA, TupleVariableSSA),
            )
            assert rvalue.non_ssa_version not in undef_vars
            undef_vars.add(rvalue.non_ssa_version)

    # 4
    ssa_defs: dict[str, int] = defaultdict(int)
    for v in ssa_lvalues:
        if v and v.name:
            ssa_defs[v.name] += 1

    for k, count in lvalue_assignments.items():
        assert ssa_defs[k] >= count

    # Helper 5/6
    def check_property_5_and_6(
        variables: list[LocalVariable], ssavars: list[LocalIRVariable]
    ) -> None:
        for var in filter(lambda x: x.name, variables):
            ssa_vars = [x for x in ssavars if x.non_ssa_version == var]
            assert len(ssa_vars) == 1
            ssa_var = ssa_vars[0]
            assert var.is_storage == ssa_var.is_storage
            if ssa_var.is_storage:
                # The placeholder of the storage it receives, and what the internal callers pass
                placeholders = [
                    r
                    for r in ssa_var.refers_to
                    if isinstance(r, LocalIRVariable) and r.location == "reference_to_storage"
                ]
                assert len(placeholders) == 1

    # 5
    check_property_5_and_6(function.parameters, function.parameters_ssa)

    # 6
    check_property_5_and_6(function.returns, function.returns_ssa)


def ssa_phi_node_properties(f: Function) -> None:
    """Every block parameter receives one argument per predecessor"""
    for node in f.nodes:
        for param in block_parameters(node, f.ssa_links):
            if not param.is_entry:
                assert len(set(node.fathers)) == len(param.read)


# TODO (hbrodin): This should probably go into another file, not specific to SSA
def dominance_properties(f: Function) -> None:
    """Verifies properties related to dominators holds

    1. Every node have an immediate dominator except entry_node which have none
    2. From every node immediate dominator there is a path via its successors to the node
    """

    def find_path(from_node: Node, to: Node) -> bool:
        visited = set()
        worklist = list(from_node.sons)
        while worklist:
            first, *worklist = worklist
            if first == to:
                return True
            visited.add(first)
            for successor in first.sons:
                if successor not in visited:
                    worklist.append(successor)
        return False

    for node in (n for n in f.nodes if n.is_reachable):
        if node is f.entry_point:
            assert node.immediate_dominator is None
        else:
            assert node.immediate_dominator is not None
            assert find_path(node.immediate_dominator, node)


def _resets(node: Node, variable: LocalVariable) -> bool:
    """node declares variable without value, which resets it to zero"""
    declared = node.variable_declaration
    return (
        declared is not None
        and declared.name == variable.name
        and declaration_resets(node)
        and declared not in node.local_variables_written
    )


def _is_used_later(
    initial_node: Node,
    variable: StateIRVariable | LocalVariable | TemporaryVariableSSA,
) -> bool:
    """True if variable may be read from initial_node on, before being written

    Reads and writes in the same node count as a read. A declaration without value writes
    the zero value (declaration_resets), as the SSA builder and verifier assume.
    """
    to_explore = {initial_node}
    explored = set()

    while to_explore:
        node = to_explore.pop()
        explored.add(node)
        if isinstance(variable, LocalVariable):
            if any(v.name == variable.name for v in node.local_variables_read):
                return True
            if any(v.name == variable.name for v in node.local_variables_written):
                return False
            if _resets(node, variable):
                return False
        if isinstance(variable, StateVariable):
            if any(
                v.name == variable.name and v.contract == variable.contract
                for v in node.state_variables_read
            ):
                return True
            if any(
                v.name == variable.name and v.contract == variable.contract
                for v in node.state_variables_written
            ):
                return False
        for son in node.sons:
            if son not in explored:
                to_explore.add(son)

    return False


def phi_values_inserted(f: Function) -> None:
    """Verifies that phi-values are inserted at the right places

    For every node that has a dominance frontier, any def (including
    phi) of a variable live in a frontier node should be a phi function there
    """

    def have_phi_for_var(
        node: Node, var: StateIRVariable | LocalIRVariable | TemporaryVariableSSA
    ) -> bool:
        """Checks if a node has a block parameter for var

        The ssa version would ideally be checked, but then
        more data flow analysis would be needed, for cases
        where a new def for var is introduced before reaching
        DF
        """
        non_ssa = var.non_ssa_version
        return any(param.non_ssa_version is non_ssa for param in node.ssa_block_params)

    for node in filter(lambda n: n.dominance_frontier, f.nodes):
        for df in node.dominance_frontier:
            for ssa in node.irs_ssa:
                if isinstance(ssa, OperationWithLValue):
                    ssa_lvalue = ssa.lvalue
                    if isinstance(
                        ssa_lvalue, (StateIRVariable, LocalIRVariable, TemporaryVariableSSA)
                    ) and _is_used_later(df, ssa_lvalue):
                        assert have_phi_for_var(df, ssa_lvalue)


def verify_properties_hold(slither: Slither) -> None:
    """Ensures that basic properties of SSA hold true"""
    for cu in slither.compilation_units:
        # Functions without a body have no SSA
        for func in (f for f in cu.functions_and_modifiers if f.nodes):
            have_ssa_if_ir(func)
            phi_values_inserted(func)
            ssa_basic_properties(func)
            ssa_phi_node_properties(func)
            dominance_properties(func)
            violations = verify_function_ssa(func)
            assert not violations, "\n".join(str(v) for v in violations)


@pytest.mark.parametrize("path", PROGRAMS, ids=lambda path: path.name)
def test_ssa_properties(path: Path, solc_binary_path) -> None:
    """The SSA of every snapshot program (test_ir_snapshots.py) has the properties of SSA"""
    verify_properties_hold(compile_program(path, solc_binary_path))


REDECLARED_IN_LOOP = """
contract C {
    function f(uint256 n) external pure returns (uint256 total) {
        do {
            uint256 i;
            i += n;
            total += i;
            n--;
        } while (n > 0);
    }
}
"""


def test_declaration_without_value_in_a_loop(slither_from_solidity_source) -> None:
    """`uint256 i;` writes no IR but resets i to zero on each iteration: no merge of i at the
    loop head, which the placement heuristic and the verifier agree on"""
    with slither_from_solidity_source(REDECLARED_IN_LOOP, "0.8.19") as slither:
        [function] = slither.get_contract_from_name("C")[0].functions_declared
        phi_values_inserted(function)
        assert verify_function_ssa(function) == []
