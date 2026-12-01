"""
Storage pointer targets for SSA construction, computed on the IR before SSA.

SSA construction needs to know which variables a write through a storage pointer may
modify, so it cannot use the points-to analysis that runs on SSA (`propagation`). This
pass answers the coarser question SSA versioning needs: the variables (state variables,
or the storage a parameter points to) a storage reference may refer to, as roots.

It is flow-insensitive within a function (each SSA builder refines the targets of its
storage pointers flow-sensitively at the root level) and interprocedural: the storage
each function returns is summarized bottom-up over the strongly connected components of
the call graph, so `p = f()`, `(, S storage y) = g()` and `f().a = 1` see what the callee
returns. A pointer whose source is not modelled (assembly arithmetic on `x.slot`) may
refer to anything (`ANY_TARGET`); `x.slot := c` with a constant c refers to the state
variables the storage layout puts at slot c.

Targets: the canonical name of a state variable, the index of a storage parameter of the
function, ("slot", i) for the slot value parameter i holds (StorageSlot.getAddressSlot:
the callers pass constant slots), or ANY_TARGET.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from slither.analyses.manager import Analysis
from slither.analyses.constant_value import folded_constant
from slither.analyses.storage_pointer.propagation import (
    holds_pointer,
    is_reference_type,
    is_storage_pointer,
    variables_at_slot,
)
from slither.analyses.storage_pointer.results import StorageCall
from slither.core.declarations.binding import inline_callee
from slither.analyses.storage_pointer.solver import strongly_connected_components
from slither.core.declarations.contract import Contract
from slither.core.declarations.function import Function
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import (
    Assignment,
    Index,
    Length,
    Member,
    Operation,
    Return,
    TypeConversion,
    Unpack,
)
from slither.slithir.variables import Constant, ReferenceVariable, TupleVariable

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit

# A slot given by a value parameter (`r.slot := slot`): the caller's argument decides
SlotParameter = tuple[str, int]
Target = str | int | SlotParameter
Targets = frozenset[Target]
ANY_TARGET = "*"
NONE: Targets = frozenset()
ANY: Targets = frozenset({ANY_TARGET})
MAX_ROUNDS = 32


def _constant_slot(value: object) -> int | None:
    slot = None
    if isinstance(value, Constant) and isinstance(value.value, int):
        slot = value.value
    elif isinstance(value, StateVariable):
        slot = folded_constant(value)
    return None if slot is None or isinstance(slot, bool) else slot


def _ir(function: Function) -> list[Operation]:
    return [ir for node in function.nodes for ir in node.irs]


class FunctionTargets:
    """Flow-insensitive root targets of the storage references of one function."""

    def __init__(self, function: Function, returns: Mapping[Function, tuple[Targets, ...]]):
        self.function = function
        self._returns = returns
        self.env: dict[object, Targets] = {}
        self._parameters = {p: i for i, p in enumerate(function.parameters)}
        for index, parameter in enumerate(function.parameters):
            if parameter.is_storage:
                self.env[parameter] = frozenset({index})

    def solve(self) -> tuple[Targets, ...]:
        operations = _ir(self.function)
        changed = True
        while changed:
            changed = False
            for ir in operations:
                changed = self._apply(ir) or changed
        return self._summary(operations)

    # region Queries

    def targets(self, value: object) -> Targets:
        """Roots a value (a pointer, a reference, a temporary) may refer to."""
        if isinstance(value, StateVariable):
            if value.is_constant or value.is_immutable:
                return NONE
            return frozenset({value.canonical_name})
        known = self.env.get(value)
        if known is not None:
            return known
        if isinstance(value, ReferenceVariable):
            return self.targets(value.points_to_origin)
        return NONE

    def definition(self, ir: Operation) -> Targets:
        """Roots the variable ir defines may refer to (for ir defining a storage pointer)."""
        if isinstance(ir, Assignment):
            return self._pointer_source(ir.rvalue)
        if isinstance(ir, Unpack):
            return self.env.get((ir.tuple, ir.index), NONE)
        return ANY

    # endregion
    # region Transfer

    def _join(self, key: object, targets: Targets) -> bool:
        current = self.env.get(key, NONE)
        if targets <= current:
            return False
        self.env[key] = current | targets
        return True

    def _apply(self, ir: Operation) -> bool:
        if ir.lvalue is None:
            return False
        if isinstance(ir, StorageCall):
            return self._call(ir)
        if isinstance(ir, (Index, Member, Length)):
            base = ir.value if isinstance(ir, Length) else ir.variable_left
            return self._join(ir.lvalue, self.targets(base))
        if not holds_pointer(ir.lvalue):
            return False
        return self._join(ir.lvalue, self._pointer_definition(ir))

    def _pointer_definition(self, ir: Operation) -> Targets:
        """Roots of a storage pointer or reference temporary ir defines."""
        if isinstance(ir, Assignment):
            if is_storage_pointer(ir.lvalue):
                return self._pointer_source(ir.rvalue)
            return self.targets(ir.rvalue)
        if isinstance(ir, Unpack):
            return self.env.get((ir.tuple, ir.index), NONE)
        if isinstance(ir, TypeConversion):
            return self.targets(ir.variable)
        return ANY if is_storage_pointer(ir.lvalue) else NONE

    def _pointer_source(self, rvalue: object) -> Targets:
        """`p = rvalue` for a storage pointer p, or `p.slot := rvalue` in assembly."""
        if is_reference_type(getattr(rvalue, "type", None)):
            return self.targets(rvalue) or ANY
        slot = _constant_slot(rvalue)
        if slot is not None:
            return self.at_slot(slot)
        index = self._parameters.get(rvalue) if isinstance(rvalue, LocalVariable) else None
        if index is not None:
            return frozenset({("slot", index)})
        return ANY

    def at_slot(self, slot: int) -> Targets:
        contract = getattr(self.function, "contract", None)
        if not isinstance(contract, Contract):
            return NONE
        return frozenset(v.canonical_name for v in variables_at_slot(contract, slot))

    def _call(self, ir: StorageCall) -> bool:
        callee = inline_callee(self.function, ir)
        lvalue = ir.lvalue
        if callee is None or lvalue is None:
            return False
        returns = self._call_returns(ir, callee)
        if not isinstance(lvalue, TupleVariable):
            return self._join(lvalue, returns[0]) if returns else False
        changed = False
        for index, targets in enumerate(returns):
            changed = self._join((lvalue, index), targets) or changed
        return changed

    def _call_returns(self, ir: StorageCall, callee: Function) -> tuple[Targets, ...]:
        if not callee.is_implemented or not callee.nodes:
            return tuple(ANY if r.is_storage else NONE for r in callee.returns)
        returns = self._returns.get(callee)
        if returns is None:
            return ()
        return tuple(self._substitute(targets, ir) for targets in returns)

    def _substitute(self, targets: Targets, ir: StorageCall) -> Targets:
        result: set[Target] = set()
        for target in targets:
            if isinstance(target, int) and target < len(ir.arguments):
                result |= self.targets(ir.arguments[target])
            elif isinstance(target, tuple) and target[1] < len(ir.arguments):
                result |= self._pointer_source(ir.arguments[target[1]])
            elif isinstance(target, str):
                result.add(target)
        return frozenset(result)

    def _summary(self, operations: Iterable[Operation]) -> tuple[Targets, ...]:
        returns = self.function.returns
        result: list[set[Target]] = [set() for _ in returns]
        for ir in operations:
            if not isinstance(ir, Return):
                continue
            values = ir.values
            if len(values) == 1 and isinstance(values[0], TupleVariable) and len(returns) > 1:
                slots = [self.env.get((values[0], i), NONE) for i in range(len(returns))]
            else:
                slots = [self.targets(value) for value in values]
            for index, targets in enumerate(slots[: len(returns)]):
                if returns[index].is_storage:
                    result[index] |= targets
        for index, variable in enumerate(returns):
            if variable.is_storage:
                result[index] |= self.env.get(variable, NONE)
        return tuple(frozenset(targets) for targets in result)

    # endregion


def _callees(functions: list[Function]) -> dict[Function, list[Function]]:
    known = set(functions)
    callees: dict[Function, list[Function]] = {}
    for function in functions:
        found = {inline_callee(function, ir) for ir in _ir(function)}
        callees[function] = [f for f in found if f is not None and f in known]
    return callees


@dataclass
class PreSSATargets:
    """The return summaries of a compilation unit's functions, and the targets of each
    function until its SSA is built (release_pre_ssa_targets)."""

    returns: dict[Function, tuple[Targets, ...]]
    functions: dict[Function, "FunctionTargets"]


def compute_pre_ssa_targets(functions: list[Function]) -> PreSSATargets:
    """Solve the return summaries bottom-up, and the targets of each function."""
    callees = _callees(functions)
    returns: dict[Function, tuple[Targets, ...]] = {}
    targets: dict[Function, FunctionTargets] = {}
    for component in strongly_connected_components(functions, callees):
        for _ in range(MAX_ROUNDS):
            changed = False
            for function in component:
                analysis = FunctionTargets(function, returns)
                summary = analysis.solve()
                changed = changed or returns.get(function) != summary
                returns[function] = summary
                targets[function] = analysis
            if not changed:
                break
        else:
            for function in component:
                returns[function] = tuple(ANY if r.is_storage else NONE for r in function.returns)
    return PreSSATargets(returns, targets)


def _unit_functions(unit: "SlitherCompilationUnit") -> list[Function]:
    """Every function SSA is built for: each contract's functions and modifiers (inherited
    copies included) and the top-level functions."""
    functions = _unit_functions_unsorted(unit)
    return sorted(functions, key=lambda f: (f.canonical_name, str(f.source_mapping)))


def _solve_unit(unit: "SlitherCompilationUnit") -> PreSSATargets:
    return compute_pre_ssa_targets(_unit_functions(unit))


# Read by the SSA construction only (slither.pipeline releases the targets once it is built)
PRE_SSA_TARGETS: Analysis[PreSSATargets] = Analysis("pre-ssa-storage-targets", _solve_unit)


def release_pre_ssa_targets(unit: "SlitherCompilationUnit") -> None:
    """Free the targets of the unit's functions once their SSA is built (only the SSA builder
    reads them; a later build solves its function again against the kept return summaries)."""
    if unit.analyses.is_cached(PRE_SSA_TARGETS):
        unit.analyses.get(PRE_SSA_TARGETS).functions.clear()


def _unit_functions_unsorted(unit: "SlitherCompilationUnit") -> set[Function]:
    functions: set[Function] = {*unit.functions_and_modifiers, *unit.functions_top_level}
    for contract in unit.contracts:
        functions.update(contract.functions)
        functions.update(contract.modifiers)
    return functions


def pre_ssa_targets(function: Function) -> FunctionTargets:
    """The targets of function, solving its whole compilation unit on first use."""
    solved = function.compilation_unit.analyses.get(PRE_SSA_TARGETS)
    analysis = solved.functions.get(function)
    if analysis is None:
        # A function created after the unit was solved: solve it alone against the summaries
        analysis = FunctionTargets(function, solved.returns)
        analysis.solve()
        solved.functions[function] = analysis
    return analysis
