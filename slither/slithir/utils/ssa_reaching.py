"""
Brute-force check of SSA merges against classic reaching definitions (crytic/slither#1102).

The definitions of each variable are computed on the non-SSA IR of a function: direct
writes, writes through a reference (the variable written through), declarations without
value (zero) and the function's entry; the SSA results of an operation add what a storage
pointer written through may alias and what a call may change. Reaching definitions then
run on the CFG, every definition killing the previous ones; on the exceptional edges of a
TRY node the try call's state results do not apply.

At every use of a local or state version in the SSA (operands, the previous version of an
SSA result, jump arguments), the definitions the version stands for must be exactly those
that reach the use: an operation's lvalue or result stands for its definition, a block
parameter for what its arguments stand for (through chains of parameters), an entry
parameter for the entry. Version 0 of a local that is not a parameter is its zero value:
only the entry and declarations without value may reach it.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Generic, TypeVar

from slither.core.cfg.node import Node, NodeType
from slither.core.declarations.function import Function
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import (
    Index,
    Length,
    Member,
    Operation,
    OperationWithLValue,
    ResultKind,
    SSAResult,
)
from slither.slithir.utils.ssa_builder import declaration_resets, is_store
from slither.slithir.utils.ssa_form import BlockParameter, SSAStep, ssa_sequence
from slither.slithir.utils.try_catch import try_call
from slither.slithir.variables import LocalIRVariable, ReferenceVariable, StateIRVariable
from slither.utils.utils import unroll

# A variable: its kind, the identity of its non-SSA variable and its name
Family = tuple[str, int, str]
# A definition: (node id, position of the operation in node.irs, kind); the entry is -1
Definition = tuple[int, int, str]
Reaching = dict[Family, frozenset[Definition]]
# A definition, the variable it defines and the SSA step that performs it (None: the start
# of the node, for a declaration)
Owned = tuple[SSAStep | None, Family, Definition]

ENTRY: Definition = (-1, -1, "entry")
_ENTRY_ONLY: frozenset[Definition] = frozenset({ENTRY})

T = TypeVar("T")


@dataclass
class ForwardFlow(Generic[T]):
    """The states before and after each node of a forward analysis on the CFG"""

    into: dict[Node, dict[Family, frozenset[T]]] = field(default_factory=dict)
    out: dict[Node, dict[Family, frozenset[T]]] = field(default_factory=dict)
    # For TRY nodes: the state reaching the catch clauses (the try call reverted)
    out_reverted: dict[Node, dict[Family, frozenset[T]]] = field(default_factory=dict)

    def edge(self, father: Node, son: Node) -> dict[Family, frozenset[T]] | None:
        if father.type is NodeType.TRY and son in father.sons_try_catch:
            return self.out_reverted.get(father)
        return self.out.get(father)


def solve_forward(
    nodes: list[Node],
    transfer: Callable[[Node, dict[Family, frozenset[T]], bool], dict[Family, frozenset[T]]],
    default: frozenset[T],
) -> ForwardFlow[T]:
    """Solve a forward analysis over the reachable nodes; transfer(node, state, reverted) is
    the state after node, where reverted drops what the try call of a TRY node defines. A
    family a predecessor does not define holds default there."""
    reachable = set(nodes)
    flow: ForwardFlow[T] = ForwardFlow()
    worklist = list(nodes)
    while worklist:
        node = worklist.pop(0)
        incoming = [flow.edge(f, node) for f in node.fathers if f in reachable]
        state = _merge([s for s in incoming if s is not None], default)
        flow.into[node] = state
        out = transfer(node, state, False)
        changed = flow.out.get(node) != out
        flow.out[node] = out
        if node.type is NodeType.TRY:
            reverted = transfer(node, state, True)
            changed = changed or flow.out_reverted.get(node) != reverted
            flow.out_reverted[node] = reverted
        if changed:
            worklist += [son for son in node.sons if son not in worklist]
    return flow


def _family(variable: object) -> Family | None:
    if isinstance(variable, StateIRVariable):
        return ("state", id(variable.non_ssa_version), variable.canonical_name)
    if isinstance(variable, LocalIRVariable):
        return ("local", id(variable.non_ssa_version), variable.name or "")
    if isinstance(variable, StateVariable):
        return ("state", id(variable), variable.canonical_name)
    if isinstance(variable, LocalVariable):
        return ("local", id(variable), variable.name or "")
    return None


def _written(ir: Operation) -> tuple[Family, bool] | None:
    """The variable an operation of the non-SSA IR writes, and whether through a reference"""
    if not isinstance(ir, OperationWithLValue) or isinstance(ir, (Index, Member, Length)):
        return None
    lvalue = ir.lvalue
    if is_store(ir):
        assert isinstance(lvalue, ReferenceVariable)
        family = _family(lvalue.points_to_origin)
        return None if family is None else (family, True)
    if not isinstance(lvalue, (LocalVariable, StateVariable)):
        return None
    family = _family(lvalue)
    return None if family is None else (family, False)


class _ReachingDefinitions:
    def __init__(self, function: Function, entry: Node) -> None:
        self._function = function
        self._nodes = reachable_nodes(entry)
        self._reachable = set(self._nodes)
        self._violations: list[str] = []
        self._defs: dict[Node, list[Owned]] = {}
        self._flow: ForwardFlow[Definition] = ForwardFlow()
        # id of an SSA version -> the definitions it stands for
        self._stands_for: dict[int, frozenset[Definition]] = {}

    def run(self) -> list[str]:
        for node in self._nodes:
            self._defs[node] = self._node_definitions(node)
        if self._violations:
            return self._violations
        self._flow = solve_forward(self._nodes, self._transfer, _ENTRY_ONLY)
        self._bind_versions()
        for node in self._nodes:
            self._check_node(node)
        return self._violations

    # region Definitions

    def _node_definitions(self, node: Node) -> list[Owned]:
        ssa = list(node.irs_ssa)
        if node.type is NodeType.PLACEHOLDER and ssa:
            placeholder = ssa.pop()
        else:
            placeholder = None
        if len(ssa) != len(node.irs):
            self._violations.append(f"{node}: {len(ssa)} SSA operations for {len(node.irs)}")
            return []
        defs: list[Owned] = []
        declared = self._declaration_reset(node)
        if declared is not None:
            defs.append((None, declared, (node.node_id, -1, "decl")))
        for position, (ir, ir_ssa) in enumerate(zip(node.irs, ssa, strict=True)):
            defs += self._operation_definitions(node, position, ir, ir_ssa)
        if placeholder is not None:
            defs += _result_definitions(node, len(node.irs), placeholder)
        return defs

    def _declaration_reset(self, node: Node) -> Family | None:
        declared = node.variable_declaration
        if declared is None or not declaration_resets(node):
            return None
        if declared in self._function.parameters:
            # A Yul function declares its parameters: they keep the arguments
            return None
        if any(isinstance(ir, OperationWithLValue) and ir.lvalue is declared for ir in node.irs):
            return None
        return _family(declared)

    def _operation_definitions(
        self, node: Node, position: int, ir: Operation, ir_ssa: Operation
    ) -> list[Owned]:
        defs: list[Owned] = []
        written = _written(ir)
        if written is not None:
            family, through_reference = written
            owner = self._owner(node, ir_ssa, family, through_reference)
            if owner is not None:
                kind = "weak" if through_reference else "strong"
                defs.append((owner, family, (node.node_id, position, kind)))
        return defs + _result_definitions(node, position, ir_ssa)

    def _owner(
        self, node: Node, ir_ssa: Operation, family: Family, through_reference: bool
    ) -> SSAStep | None:
        """The SSA step defining what the non-SSA operation writes"""
        if not through_reference:
            return ir_ssa
        for result in ir_ssa.ssa_results:
            if result.kind is ResultKind.WEAK and _family(result.lvalue) == family:
                return result
        self._violations.append(f"{node}: {ir_ssa} writes through {family[2]} without a version")
        return None

    # endregion
    # region Reaching definitions

    def _transfer(self, node: Node, state: Reaching, reverted: bool) -> Reaching:
        out = dict(state)
        tried = _tried_ssa(node) if reverted else None
        for owner, family, definition in self._defs[node]:
            if tried is not None and _is_state_result_of(owner, tried):
                continue
            out[family] = frozenset({definition})
        return out

    # endregion
    # region What each SSA version stands for

    def _bind_versions(self) -> None:
        params: list[BlockParameter] = []
        for node in self._nodes:
            for owner, _, definition in self._defs[node]:
                lvalue = getattr(owner, "lvalue", None)
                if lvalue is not None:
                    self._stands_for[id(lvalue)] = frozenset({definition})
            for step in ssa_sequence(node):
                if not isinstance(step, BlockParameter):
                    continue
                if step.is_entry:
                    self._stands_for[id(step.lvalue)] = _ENTRY_ONLY
                else:
                    params.append(step)
        changed = True
        while changed:
            changed = False
            for param in params:
                merged: set[Definition] = set()
                for father, argument in param.incoming:
                    if father is not None and father in self._reachable:
                        merged |= self._argument_stands_for(father, param.node, argument)
                if frozenset(merged) != self._stands_for.get(id(param.lvalue)):
                    self._stands_for[id(param.lvalue)] = frozenset(merged)
                    changed = True

    def _argument_stands_for(
        self, father: Node, node: Node, argument: object
    ) -> frozenset[Definition]:
        """A zero value passed on an edge stands for the zero definitions reaching it"""
        if isinstance(argument, LocalIRVariable) and is_zero_version(argument, self._function):
            family = _family(argument)
            assert family is not None
            reaching = (self._flow.edge(father, node) or {}).get(family, _ENTRY_ONLY)
            return reaching & self._zero_definitions(family)
        return self._stands_for.get(id(argument), frozenset())

    def _zero_definitions(self, family: Family) -> frozenset[Definition]:
        zeros = {ENTRY}
        for node in self._nodes:
            for _, defined, definition in self._defs[node]:
                if defined == family and definition[2] == "decl":
                    zeros.add(definition)
        return frozenset(zeros)

    # endregion
    # region Checks

    def _check_node(self, node: Node) -> None:
        state = dict(self._flow.into[node])
        owned: dict[int, list[tuple[Family, Definition]]] = {}
        for owner, family, definition in self._defs[node]:
            if owner is None:
                state[family] = frozenset({definition})
            else:
                owned.setdefault(id(owner), []).append((family, definition))
        for step in ssa_sequence(node):
            for used in _uses(step):
                self._check_use(node, used, state)
            for family, definition in owned.get(id(step), []):
                state[family] = frozenset({definition})
        for son in node.sons:
            reaching = self._flow.edge(node, son) or {}
            for argument in node.ssa_jump_args(son) or []:
                self._check_use(node, argument, reaching)

    def _check_use(self, node: Node, used: object, state: Reaching) -> None:
        if not isinstance(used, (LocalIRVariable, StateIRVariable)):
            return
        if isinstance(used, LocalIRVariable) and used.function is not self._function:
            return
        family = _family(used)
        assert family is not None
        reaching = state.get(family, _ENTRY_ONLY)
        if is_zero_version(used, self._function):
            if not reaching <= self._zero_definitions(family):
                self._report(node, used, "the zero value", reaching)
            return
        stands_for = self._stands_for.get(id(used))
        if stands_for is None:
            self._violations.append(f"{node}: {used} has no definition")
        elif stands_for != reaching:
            self._report(node, used, str(sorted(stands_for)), reaching)

    def _report(
        self, node: Node, used: object, stands_for: str, reaching: frozenset[Definition]
    ) -> None:
        message = f"{node}: {used} stands for {stands_for} where {sorted(reaching)} reach"
        self._violations.append(message)

    # endregion


def _result_definitions(node: Node, position: int, ir_ssa: Operation) -> list[Owned]:
    """What a store's ALIAS results and a call's STATE results define"""
    defs: list[Owned] = []
    for result in ir_ssa.ssa_results:
        family = _family(result.lvalue)
        if result.kind is not ResultKind.WEAK and family is not None:
            defs.append((result, family, (node.node_id, position, result.kind.value)))
    return defs


def _tried_ssa(node: Node) -> Operation | None:
    """The SSA copy of the try call of a TRY node"""
    if node.type is not NodeType.TRY:
        return None
    position = node.irs.index(try_call(node))
    return node.irs_ssa[position]


def _is_state_result_of(owner: SSAStep | None, operation: Operation) -> bool:
    return (
        isinstance(owner, SSAResult)
        and owner.kind is ResultKind.STATE
        and owner.operation is operation
    )


def is_zero_version(variable: object, function: Function) -> bool:
    """Version 0 of a local that is not a parameter: its zero value, defined at entry and by
    its declarations without value"""
    if not isinstance(variable, LocalIRVariable) or variable.index != 0:
        return False
    return all(variable is not p for p in function.parameters_ssa)


def reachable_nodes(entry: Node) -> list[Node]:
    order: list[Node] = []
    seen = {entry}
    worklist = [entry]
    while worklist:
        node = worklist.pop()
        order.append(node)
        for son in node.sons:
            if son not in seen:
                seen.add(son)
                worklist.append(son)
    return order


def _merge(
    states: list[dict[Family, frozenset[T]]], default: frozenset[T]
) -> dict[Family, frozenset[T]]:
    families = {family for state in states for family in state}
    merged: dict[Family, frozenset[T]] = {}
    for family in families:
        values: set[T] = set()
        for state in states:
            values |= state.get(family, default)
        merged[family] = frozenset(values)
    return merged


def _uses(step: SSAStep) -> list[object]:
    if isinstance(step, BlockParameter):
        return []
    if isinstance(step, SSAResult):
        # The sources of a state result are versions of other functions
        return [step.previous] if step.kind is ResultKind.STATE else list(step.read)
    return list(unroll(step.read))


def check_reaching_definitions(function: Function) -> list[str]:
    """Where the SSA disagrees with reaching definitions on the non-SSA IR (empty if nowhere)"""
    entry = function.entry_point
    if not function.is_implemented or entry is None:
        return []
    return _ReachingDefinitions(function, entry).run()
