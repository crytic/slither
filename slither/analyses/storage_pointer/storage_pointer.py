"""
Interprocedural storage pointer analysis.

compute_storage_pointers solves, for every function of a compilation unit:

1. bottom-up, a FunctionSummary of the storage each function returns, reads and
   writes through its storage parameters (worklist over the call graph, so recursion
   reaches a fixpoint);
2. top-down, the state variables each storage parameter may be bound to, from the
   arguments of every call site.

The state variables reached through storage pointers are then merged into the
read/write sets of the nodes and functions, so a write such as "p.a = 1" with
"S storage p = s" counts as a write of s. Callers get precise per call site
effects through all_state_variables_written / call_site_state_writes: a library
function writing its storage argument only writes the state variable passed at
that call site.
"""

from collections import defaultdict, deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from slither.analyses.access_path import ParamRoot, StateRoot
from slither.analyses.storage_pointer.pointer_analysis import (
    EMPTY_SUMMARY,
    FunctionPointerInfo,
    FunctionSummary,
    PointerAnalysis,
    StorageCall,
    StorageLocation,
    storage_callee,
)
from slither.core.cfg.node import Node
from slither.core.declarations.function import Function
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.slithir.utils.utils import CallArgument


if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit

KEY = "STORAGE_POINTER_ANALYSIS"

Bindings = dict[int, frozenset[StateVariable]]


@dataclass(frozen=True)
class StoragePointerResult:
    """Storage pointer information of a function, stored in function.context[KEY]"""

    info: FunctionPointerInfo
    bindings: Bindings

    @property
    def summary(self) -> FunctionSummary:
        return self.info.summary

    def resolve(self, locations: Iterable[StorageLocation]) -> frozenset[StateVariable]:
        """State variables designated by locations, parameter roots resolved by the call sites"""
        return resolve(locations, self.bindings)


def resolve(
    locations: Iterable[StorageLocation], bindings: Mapping[int, Iterable[StateVariable]]
) -> frozenset[StateVariable]:
    result: set[StateVariable] = set()
    for location in locations:
        root = location.root
        if isinstance(root, ParamRoot):
            result |= set(bindings.get(root.index, ()))
        elif isinstance(root, StateRoot):
            result.add(root.variable)
    return frozenset(result)


def _functions(compilation_unit: "SlitherCompilationUnit") -> list[Function]:
    functions: set[Function] = set(compilation_unit.functions_and_modifiers)
    functions |= set(compilation_unit.functions_top_level)
    return sorted(functions, key=lambda f: (f.canonical_name, str(f.source_mapping)))


def _callers(functions: list[Function]) -> dict[Function, set[Function]]:
    callers: dict[Function, set[Function]] = defaultdict(set)
    for function in functions:
        for node in function.nodes:
            for ir in node.irs:
                callee = storage_callee(ir)
                if callee is not None:
                    callers[callee].add(function)
    return callers


def solve_summaries(functions: list[Function]) -> dict[Function, FunctionPointerInfo]:
    """Bottom-up fixpoint of the function summaries"""
    callers = _callers(functions)
    summaries: dict[Function, FunctionSummary] = {}
    infos: dict[Function, FunctionPointerInfo] = {}
    worklist = deque(functions)
    queued = set(functions)
    while worklist:
        function = worklist.popleft()
        queued.discard(function)
        info = PointerAnalysis(function, summaries).run()
        infos[function] = info
        if summaries.get(function, EMPTY_SUMMARY) == info.summary:
            continue
        summaries[function] = info.summary
        for caller in callers.get(function, set()) - queued:
            worklist.append(caller)
            queued.add(caller)
    return infos


def solve_bindings(infos: Mapping[Function, FunctionPointerInfo]) -> dict[Function, Bindings]:
    """Top-down fixpoint of the state variables bound to each storage parameter"""
    bindings: dict[Function, dict[int, set[StateVariable]]] = defaultdict(lambda: defaultdict(set))
    worklist = deque(infos)
    queued = set(infos)
    while worklist:
        caller = worklist.popleft()
        queued.discard(caller)
        for ir, arguments in infos[caller].call_arguments.items():
            callee = storage_callee(ir)
            if callee is None:
                continue
            changed = False
            for index, locations in arguments.items():
                bound = resolve(locations, bindings[caller])
                changed |= not bound <= bindings[callee][index]
                bindings[callee][index] |= bound
            if changed and callee in infos and callee not in queued:
                worklist.append(callee)
                queued.add(callee)
    return {
        function: {index: frozenset(bound) for index, bound in function_bindings.items()}
        for function, function_bindings in bindings.items()
    }


def _apply(function: Function, result: StoragePointerResult) -> None:
    info = result.info
    for node in function.nodes:
        written_through = info.written_through.get(node, set()) - info.repointed.get(node, set())
        node.add_storage_pointer_accesses(
            read=result.resolve(info.node_reads.get(node, set())),
            written=result.resolve(info.node_writes.get(node, set())),
            written_through=written_through,
        )
    function.update_read_write_from_nodes()


def compute_storage_pointers(compilation_unit: "SlitherCompilationUnit") -> None:
    """Run the analysis on every function and merge its results into the read/write sets"""
    functions = _functions(compilation_unit)
    infos = solve_summaries(functions)
    bindings = solve_bindings(infos)
    for function in functions:
        result = StoragePointerResult(infos[function], bindings.get(function, {}))
        function.context[KEY] = result
        _apply(function, result)


# region API


def storage_pointer_result(function: Function) -> StoragePointerResult | None:
    result = function.context.get(KEY)
    return result if isinstance(result, StoragePointerResult) else None


def points_to(function: Function, variable: Variable) -> frozenset[StateVariable]:
    """State variables a storage pointer of function may refer to"""
    result = storage_pointer_result(function)
    if result is None:
        return frozenset()
    return result.resolve(result.info.points_to.get(variable, frozenset()))


def _call_site_locations(ir: StorageCall, writes: bool) -> frozenset[StateVariable]:
    result = storage_pointer_result(ir.node.function)
    if result is None:
        return frozenset()
    accesses = result.info.call_writes if writes else result.info.call_reads
    return result.resolve(accesses.get(ir, frozenset()))


def call_site_state_writes(ir: StorageCall) -> frozenset[StateVariable]:
    """
    State variables written through storage pointers by the call ir, the callee storage
    parameters being bound to this call's arguments (includes transitive callees)
    """
    return _call_site_locations(ir, writes=True)


def call_site_state_reads(ir: StorageCall) -> frozenset[StateVariable]:
    """Read counterpart of call_site_state_writes"""
    return _call_site_locations(ir, writes=False)


def call_state_variable_nodes(
    ir: StorageCall,
) -> tuple[dict[StateVariable, set[Node]], dict[StateVariable, set[Node]]]:
    """
    (reads, writes): the state variables accessed by the callee of ir and its transitive
    callees, with the nodes accessing them. Accesses through storage parameters are
    limited to the state variables reachable from the arguments of this call site.
    """
    reads: dict[StateVariable, set[Node]] = defaultdict(set)
    writes: dict[StateVariable, set[Node]] = defaultdict(set)
    callee = storage_callee(ir)
    if callee is None:
        return reads, writes
    nodes = callee.all_nodes()
    allowed_reads = set(call_site_state_reads(ir))
    allowed_writes = set(call_site_state_writes(ir))
    for function in {node.function for node in nodes}:
        allowed_reads |= set(context_free_state_variables_read(function))
        allowed_writes |= set(context_free_state_variables_written(function))
    for node in nodes:
        for variable in set(node.state_variables_read) & allowed_reads:
            reads[variable].add(node)
        for variable in set(node.state_variables_written) & allowed_writes:
            writes[variable].add(node)
    return reads, writes


def node_state_variables_written_through_parameters(node: Node) -> frozenset[StateVariable]:
    """
    State variables node writes only through the storage parameters of its function:
    which of them a call writes depends on the arguments of that call site
    """
    result = storage_pointer_result(node.function)
    if result is None:
        return frozenset()
    locations = result.info.node_writes.get(node, set())
    through = result.resolve(loc for loc in locations if isinstance(loc.root, ParamRoot))
    direct = result.resolve(loc for loc in locations if isinstance(loc.root, StateRoot))
    return frozenset(through - direct)


def context_free_state_variables_written(function: Function) -> list[StateVariable]:
    """
    State variables written by function whatever the arguments of its storage parameters.
    Writes through storage parameters are attributed to callers by
    transitive_state_variables_written instead.
    """
    result = storage_pointer_result(function)
    if result is None:
        return function.state_variables_written
    return _context_free(function.state_variables_written, result, writes=True)


def context_free_state_variables_read(function: Function) -> list[StateVariable]:
    """Read counterpart of context_free_state_variables_written"""
    result = storage_pointer_result(function)
    if result is None:
        return function.state_variables_read
    return _context_free(function.state_variables_read, result, writes=False)


def _context_free(
    accessed: list[StateVariable], result: StoragePointerResult, writes: bool
) -> list[StateVariable]:
    info = result.info
    node_accesses = info.node_writes if writes else info.node_reads
    through_parameters: set[StateVariable] = set()
    direct: set[StateVariable] = set()
    for locations in node_accesses.values():
        for location in locations:
            root = location.root
            if isinstance(root, ParamRoot):
                through_parameters |= result.bindings.get(root.index, frozenset())
            elif isinstance(root, StateRoot):
                direct.add(root.variable)
    return [v for v in accessed if v in direct or v not in through_parameters]


def _paired_ssa_calls(function: Function) -> list[tuple[StorageCall, StorageCall]]:
    """Storage calls of function with their SSA counterpart (SSA keeps the calls order)"""
    pairs: list[tuple[StorageCall, StorageCall]] = []
    for node in function.nodes:
        calls = [ir for ir in node.irs if isinstance(ir, StorageCall)]
        calls_ssa = [ir for ir in node.irs_ssa if isinstance(ir, StorageCall)]
        if len(calls) != len(calls_ssa):
            continue
        pairs += [
            (ir, ssa)
            for ir, ssa in zip(calls, calls_ssa, strict=True)
            if ir.function == ssa.function
        ]
    return pairs


def storage_call_dependencies(
    function: Function,
) -> list[tuple[StateVariable, list[CallArgument]]]:
    """
    Values stored into state variables by the calls of function through storage
    parameters, as (state variable, SSA arguments of the call whose value is stored)
    """
    result = storage_pointer_result(function)
    if result is None:
        return []
    dependencies: list[tuple[StateVariable, list[CallArgument]]] = []
    for ir, ssa in _paired_ssa_calls(function):
        for location, indexes in result.info.call_write_dependencies.get(ir, {}).items():
            arguments = [ssa.arguments[index] for index in sorted(indexes)]
            dependencies += [(variable, arguments) for variable in result.resolve([location])]
    return dependencies


def transitive_state_variables_written(function: Function) -> list[StateVariable]:
    """State variables written by function and its callees through storage pointers"""
    result = storage_pointer_result(function)
    if result is None:
        return []
    return list(result.resolve(result.summary.writes))


def transitive_state_variables_read(function: Function) -> list[StateVariable]:
    """Read counterpart of transitive_state_variables_written"""
    result = storage_pointer_result(function)
    if result is None:
        return []
    return list(result.resolve(result.summary.reads))


# endregion
