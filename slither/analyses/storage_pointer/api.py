"""Queries on the results of the storage pointer analysis (see the package docstring)."""

from slither.analyses.access_path import AccessPath, ParamRoot
from slither.analyses.storage_pointer.domain import (
    EMPTY,
    CallBinding,
    PathSet,
    is_strong,
)
from slither.analyses.storage_pointer.results import (
    CallInfo,
    FunctionSummary,
    StorageCall,
)
from slither.analyses.storage_pointer.solver import (
    KEY,
    Bindings,
    StoragePointerResult,
    resolve,
    state_variables,
)
from slither.core.cfg.node import Node
from slither.core.declarations.function import Function
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import Operation
from slither.slithir.utils.utils import CallArgument


def storage_pointer_result(function: Function) -> StoragePointerResult | None:
    result = function.context.get(KEY)
    return result if isinstance(result, StoragePointerResult) else None


def function_summary(function: Function) -> FunctionSummary | None:
    result = storage_pointer_result(function)
    return None if result is None else result.summary


# region Points-to


def points_to_paths(function: Function, variable: object) -> PathSet:
    """Paths a storage reference of function may refer to, in the function's own terms.

    For an SSA variable the answer holds where that version is defined (flow-sensitive);
    for a non-SSA variable it is the union over its versions. Parameter roots stand for
    what callers pass (see `resolved_points_to`).
    """
    result = storage_pointer_result(function)
    if result is None:
        return EMPTY
    info = result.info
    known = info.points_to.get(variable)
    if known is not None:
        return known
    return info.by_variable.get(variable, EMPTY)


def resolved_points_to(function: Function, variable: object) -> PathSet:
    """points_to_paths with the parameter roots replaced by the arguments of every caller."""
    result = storage_pointer_result(function)
    if result is None:
        return EMPTY
    return result.resolve(points_to_paths(function, variable))


def points_to(function: Function, variable: object) -> frozenset[StateVariable]:
    """State variables a storage pointer of function may refer to."""
    return state_variables(resolved_points_to(function, variable))


def may_alias(function: Function, left: object, right: object) -> bool:
    """True if two storage references of function may overlap."""
    left_paths = points_to_paths(function, left)
    right_paths = points_to_paths(function, right)
    return any(a.may_alias(b) for a in left_paths for b in right_paths)


def store_targets(ir: Operation) -> tuple[PathSet, bool]:
    """(locations, strong) of an SSA operation writing through a reference.

    strong: the write overwrites exactly one known location (a strong update); otherwise
    each location may or may not be written (a weak update).
    """
    node = ir.node
    result = storage_pointer_result(node.function)
    if result is None:
        return EMPTY, False
    paths = result.info.stores.get(ir)
    if paths is None:
        return EMPTY, False
    return paths, is_strong(paths)


# endregion
# region Calls


def call_info(ir: Operation) -> CallInfo | None:
    """The analysis of a call (SSA or not) to an internal, library or modifier function."""
    result = storage_pointer_result(ir.node.function)
    if result is None:
        return None
    info = result.info
    return info.calls.get(info.ssa_calls.get(ir, ir))


def call_site_state_writes(ir: StorageCall) -> frozenset[StateVariable]:
    """State variables the call ir writes through storage pointers, its callee's storage
    parameters bound to this call's arguments (transitive callees included)"""
    info = call_info(ir)
    result = storage_pointer_result(ir.node.function)
    if info is None or result is None:
        return frozenset()
    return state_variables(result.resolve(info.writes))


def call_site_state_reads(ir: StorageCall) -> frozenset[StateVariable]:
    """Read counterpart of call_site_state_writes"""
    info = call_info(ir)
    result = storage_pointer_result(ir.node.function)
    if info is None or result is None:
        return frozenset()
    return state_variables(result.resolve(info.reads))


def _resolved_binding(call: CallInfo, caller: Function, bindings: Bindings) -> Bindings:
    return {i: resolve(paths, caller, bindings) for i, paths in call.binding.pointers.items()}


def call_state_variable_nodes(
    ir: StorageCall,
) -> tuple[dict[StateVariable, set[Node]], dict[StateVariable, set[Node]]]:
    """(reads, writes): the state variables accessed by the callee of ir and its transitive
    callees, with the nodes accessing them.

    Context-sensitive: each callee is walked with its storage parameters bound to the
    arguments of the call chain from ir, so a function writing its parameter only
    writes, here, the state variables reachable from this call's arguments.
    """
    reads: dict[StateVariable, set[Node]] = {}
    writes: dict[StateVariable, set[Node]] = {}
    caller = storage_pointer_result(ir.node.function)
    info = call_info(ir)
    if caller is None or info is None:
        return reads, writes
    binding = _resolved_binding(info, caller.info.function, caller.bindings)
    walk = _ContextWalk(reads, writes)
    walk.visit(info.binding.callee, binding)
    return reads, writes


class _ContextWalk:
    """Accesses of a call tree, each function under the binding of its call chain."""

    def __init__(
        self, reads: dict[StateVariable, set[Node]], writes: dict[StateVariable, set[Node]]
    ) -> None:
        self._reads = reads
        self._writes = writes
        self._visited: set[tuple[Function, tuple[tuple[int, PathSet], ...]]] = set()

    def visit(self, function: Function, binding: Bindings) -> None:
        worklist = [(function, binding)]
        while worklist:
            function, binding = worklist.pop()
            key = (function, tuple(sorted(binding.items(), key=lambda item: item[0])))
            result = storage_pointer_result(function)
            if key in self._visited or result is None:
                continue
            self._visited.add(key)
            self._add_nodes(function, result, binding)
            for call in result.info.calls.values():
                callee = call.binding.callee
                worklist.append((callee, _resolved_binding(call, function, binding)))

    def _add_nodes(self, function: Function, result: StoragePointerResult, binding: Bindings):
        info = result.info
        free_reads = set(context_free_state_variables_read(function))
        free_writes = set(context_free_state_variables_written(function))
        for node in function.nodes:
            read = set(node.state_variables_read) & free_reads
            read |= state_variables(resolve(info.node_reads.get(node, EMPTY), function, binding))
            written = set(node.state_variables_written) & free_writes
            written |= state_variables(
                resolve(info.node_writes.get(node, EMPTY), function, binding)
            )
            for variable in read:
                self._reads.setdefault(variable, set()).add(node)
            for variable in written:
                self._writes.setdefault(variable, set()).add(node)


def call_bindings(ir: StorageCall) -> CallBinding | None:
    """How the call binds its callee's parameters, in the caller's terms."""
    info = call_info(ir)
    return None if info is None else info.binding


# endregion
# region Read and write sets


def node_state_variables_written_through_parameters(node: Node) -> frozenset[StateVariable]:
    """State variables node writes only through the storage parameters of its function:
    which of them a call writes depends on the arguments of that call site"""
    result = storage_pointer_result(node.function)
    if result is None:
        return frozenset()
    paths = result.info.node_writes.get(node, EMPTY)
    through = result.resolve(p for p in paths if isinstance(p.root, ParamRoot))
    direct = [p for p in paths if not isinstance(p.root, ParamRoot)]
    return state_variables(through) - state_variables(direct)


def _context_free(
    accessed: list[StateVariable], result: StoragePointerResult, writes: bool
) -> list[StateVariable]:
    cached = result.context_free.get(writes)
    if cached is not None:
        return cached
    info = result.info
    node_accesses = info.node_writes if writes else info.node_reads
    through_parameters: set[AccessPath] = set()
    direct: set[StateVariable] = set()
    for paths in node_accesses.values():
        through_parameters |= {p for p in paths if isinstance(p.root, ParamRoot)}
        direct |= state_variables(p for p in paths if not isinstance(p.root, ParamRoot))
    through = state_variables(result.resolve(through_parameters))
    free = [v for v in accessed if v in direct or v not in through]
    result.context_free[writes] = free
    return free


def context_free_state_variables_written(function: Function) -> list[StateVariable]:
    """State variables written by function whatever the arguments of its storage parameters.
    Writes through storage parameters are attributed to callers by
    transitive_state_variables_written instead."""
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


def transitive_state_variables_written(function: Function) -> list[StateVariable]:
    """State variables written by function and its callees through storage pointers"""
    result = storage_pointer_result(function)
    if result is None:
        return []
    return list(state_variables(result.resolve(result.summary.writes)))


def transitive_state_variables_read(function: Function) -> list[StateVariable]:
    """Read counterpart of transitive_state_variables_written"""
    result = storage_pointer_result(function)
    if result is None:
        return []
    return list(state_variables(result.resolve(result.summary.reads)))


def storage_call_dependencies(
    function: Function,
) -> list[tuple[StateVariable, list[CallArgument]]]:
    """Values stored into state variables by the calls of function through storage
    parameters, as (state variable, SSA arguments of the call whose value is stored)"""
    result = storage_pointer_result(function)
    if result is None:
        return []
    dependencies: list[tuple[StateVariable, list[CallArgument]]] = []
    for ir, call in result.info.calls.items():
        if not isinstance(ir, StorageCall):
            continue
        for location, indexes in call.write_dependencies.items():
            arguments = [ir.arguments[i] for i in sorted(indexes) if i < len(ir.arguments)]
            for variable in state_variables(result.resolve([location])):
                dependencies.append((variable, arguments))
    return dependencies


# endregion
