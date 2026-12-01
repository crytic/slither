"""
Interprocedural driver of the storage pointer analysis.

1. Bottom-up: the call graph (internal, library and modifier calls) is split into
   strongly connected components, solved callees first. Within a component the
   functions are re-analyzed until their summaries are stable; paths are k-limited
   and sets widened, and a component that does not stabilize within `MAX_ROUNDS`
   gets conservative summaries, so the analysis terminates. Each component is solved
   twice: without, then with the soundness completion (`PointsToSolver`), so a callee
   of the same component whose summary is still empty does not make its callers' pointers
   unknown.
2. Top-down: the storage each parameter may be bound to, from the arguments of every
   call site (a worklist over the callers). Externally callable functions also receive
   unknown storage from outside the compilation unit.

The result maps each function to its StoragePointerResult (`STORAGE_POINTERS`, requested
from the compilation unit's analysis manager), and the state variables accessed through
storage pointers are merged into the read/write sets of its nodes.
"""

from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from slither.analyses.manager import Analysis
from slither.analyses.access_path import AccessPath, ParamRoot, StateRoot
from slither.analyses.storage_pointer.collect import EffectCollector
from slither.analyses.storage_pointer.domain import (
    ANY,
    EMPTY,
    CallBinding,
    PathSet,
    normalize,
    substitute,
)
from slither.analyses.storage_pointer.propagation import PointsToSolver
from slither.core.declarations.binding import inline_callee
from slither.analyses.storage_pointer.results import (
    FunctionPointsTo,
    FunctionSummary,
)
from slither.core.declarations.function import Function
from slither.core.variables.state_variable import StateVariable

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit

MAX_ROUNDS = 32

Bindings = Mapping[int, PathSet]


@dataclass(frozen=True)
class StoragePointerResult:
    """Analysis of a function and the storage its parameters may be bound to."""

    info: FunctionPointsTo
    bindings: Bindings = field(default_factory=dict)
    # Memoized context-free read (False) and write (True) sets (see storage_pointer.api)
    context_free: dict[bool, list[StateVariable]] = field(
        default_factory=dict, compare=False, hash=False
    )

    @property
    def summary(self) -> FunctionSummary:
        return self.info.summary

    def resolve(self, paths: Iterable[AccessPath]) -> PathSet:
        """Paths with this function's parameter roots replaced by what callers pass."""
        return resolve(paths, self.info.function, self.bindings)


def resolve(paths: Iterable[AccessPath], function: Function, bindings: Bindings) -> PathSet:
    """Replace the parameter roots of `function` by their bindings (unbound: nothing)."""
    pointers = {i: bindings.get(i, EMPTY) for i in range(len(function.parameters))}
    return substitute(paths, CallBinding(function, pointers))


def state_variables(paths: Iterable[AccessPath]) -> frozenset[StateVariable]:
    """The declared state variables among the roots of paths.

    Raw slots and unknown storage (`ANY`) name no state variable and are left out.
    """
    return frozenset(p.root.variable for p in paths if isinstance(p.root, StateRoot))


def analyze_function(
    function: Function, summaries: Mapping[Function, FunctionSummary], complete: bool = True
) -> FunctionPointsTo:
    solver = PointsToSolver(function, summaries, complete)
    solver.solve()
    return EffectCollector(solver, summaries).run()


# region Call graph


def storage_pointer_functions(compilation_unit: "SlitherCompilationUnit") -> list[Function]:
    """The functions the analysis runs on, in a deterministic order."""
    functions: set[Function] = set(compilation_unit.functions_and_modifiers)
    functions |= set(compilation_unit.functions_top_level)
    # The compilation unit does not list the functions holding state variable initializers
    for contract in compilation_unit.contracts:
        functions |= {f for f in contract.functions_declared if f.is_constructor_variables}
    return sorted(functions, key=lambda f: (f.canonical_name, str(f.source_mapping)))


def callees_among(functions: list[Function], ssa: bool = True) -> dict[Function, list[Function]]:
    """The callees of each function among functions whose storage the call may touch, in the
    order of the calls (the SSA operations, or the non-SSA ones before SSA is built)."""
    known = set(functions)
    callees: dict[Function, list[Function]] = {}
    for function in functions:
        found: dict[Function, None] = {}
        for node in function.nodes:
            for ir in node.irs_ssa if ssa else node.irs:
                callee = inline_callee(function, ir)
                if callee is not None and callee in known:
                    found[callee] = None
        callees[function] = list(found)
    return callees


def strongly_connected_components(
    functions: list[Function], callees: Mapping[Function, list[Function]]
) -> list[list[Function]]:
    """Tarjan's algorithm, iteratively; components come callees first."""
    index: dict[Function, int] = {}
    low: dict[Function, int] = {}
    stack: list[Function] = []
    on_stack: set[Function] = set()
    components: list[list[Function]] = []
    for root in functions:
        if root in index:
            continue
        work: list[tuple[Function, int]] = [(root, 0)]
        while work:
            function, position = work.pop()
            if position == 0:
                index[function] = low[function] = len(index)
                stack.append(function)
                on_stack.add(function)
            successors = callees.get(function, [])
            if position < len(successors):
                work.append((function, position + 1))
                successor = successors[position]
                if successor not in index:
                    work.append((successor, 0))
                elif successor in on_stack:
                    low[function] = min(low[function], index[successor])
                continue
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[function])
            if low[function] == index[function]:
                components.append(_pop_component(function, stack, on_stack))
    return components


def _pop_component(
    root: Function, stack: list[Function], on_stack: set[Function]
) -> list[Function]:
    component: list[Function] = []
    while True:
        function = stack.pop()
        on_stack.discard(function)
        component.append(function)
        if function is root:
            return component


# endregion
# region Summaries


def conservative_summary(function: Function) -> FunctionSummary:
    """Whatever the function receives may be read and written; it returns unknown storage."""
    received = frozenset(
        AccessPath(ParamRoot(function, i), (), True)
        for i, p in enumerate(function.parameters)
        if p.is_storage
    )
    returns = tuple(ANY if r.is_storage else EMPTY for r in function.returns)
    return FunctionSummary(returns, received | ANY, received | ANY)


def solve_summaries(
    functions: list[Function],
) -> dict[Function, FunctionPointsTo]:
    callees = callees_among(functions)
    summaries: dict[Function, FunctionSummary] = {}
    infos: dict[Function, FunctionPointsTo] = {}
    for component in strongly_connected_components(functions, callees):
        recursive = len(component) > 1 or component[0] in callees[component[0]]
        # Within a recursive component, complete only once the summaries are stable
        for complete in (False, True) if recursive else (True,):
            _solve_component(component, recursive, complete, summaries, infos)
    return infos


def _solve_component(
    component: list[Function],
    recursive: bool,
    complete: bool,
    summaries: dict[Function, FunctionSummary],
    infos: dict[Function, FunctionPointsTo],
) -> None:
    for _ in range(MAX_ROUNDS):
        changed = False
        for function in component:
            info = analyze_function(function, summaries, complete)
            infos[function] = info
            changed = changed or summaries.get(function) != info.summary
            summaries[function] = info.summary
        if not changed or not recursive:
            return
    for function in component:
        summaries[function] = conservative_summary(function)
    for function in component:
        infos[function] = analyze_function(function, summaries, complete)


# endregion
# region Bindings


def solve_bindings(
    infos: Mapping[Function, FunctionPointsTo],
) -> dict[Function, dict[int, PathSet]]:
    """Top-down fixpoint of the storage bound to each storage parameter."""
    bindings: dict[Function, dict[int, PathSet]] = {f: _external_bindings(f) for f in infos}
    worklist = deque(infos)
    queued = set(infos)
    while worklist:
        caller = worklist.popleft()
        queued.discard(caller)
        for call in infos[caller].calls.values():
            callee = call.binding.callee
            if callee not in bindings:
                continue
            if _bind(call.binding, caller, bindings) and callee not in queued:
                worklist.append(callee)
                queued.add(callee)
    return bindings


def _bind(
    binding: CallBinding, caller: Function, bindings: dict[Function, dict[int, PathSet]]
) -> bool:
    changed = False
    target = bindings[binding.callee]
    for index, paths in binding.pointers.items():
        resolved = resolve(paths, caller, bindings[caller])
        current = target.get(index, EMPTY)
        joined = normalize(current | resolved)
        if joined != current:
            target[index] = joined
            changed = True
    return changed


def _external_bindings(function: Function) -> dict[int, PathSet]:
    """A public library function receives storage slots from callers outside the unit."""
    if function.visibility not in ("public", "external"):
        return {}
    return {i: ANY for i, p in enumerate(function.parameters) if p.is_storage}


# endregion


def compute_storage_pointers(
    compilation_unit: "SlitherCompilationUnit",
) -> dict[Function, StoragePointerResult]:
    """Run the analysis on every function and merge its results into the read/write sets.
    Request STORAGE_POINTERS rather than calling this."""
    functions = storage_pointer_functions(compilation_unit)
    # The read/write sets read below are the ones before the merge
    for function in functions:
        function.read_write_pending = False
    infos = solve_summaries(functions)
    bindings = solve_bindings(infos)
    results: dict[Function, StoragePointerResult] = {}
    for function in functions:
        result = StoragePointerResult(infos[function], bindings.get(function, {}))
        results[function] = result
        _merge_into_nodes(function, result)
    return results


# The points-to result of each function; computing it completes the read/write sets of the
# nodes and functions (Function.read_write_pending)
STORAGE_POINTERS: Analysis[dict[Function, StoragePointerResult]] = Analysis(
    "storage-pointers", compute_storage_pointers
)


def _merge_into_nodes(function: Function, result: StoragePointerResult) -> None:
    info = result.info
    for node in function.nodes:
        written_through = info.written_through.get(node, set()) - info.repointed.get(node, set())
        node.add_storage_pointer_accesses(
            read=state_variables(result.resolve(info.node_reads.get(node, EMPTY))),
            written=state_variables(result.resolve(info.node_writes.get(node, EMPTY))),
            written_through=written_through,
        )
    function.update_read_write_from_nodes()
