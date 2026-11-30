"""
Storage accesses of one function, from its solved points-to sets.

A write through a reference (`p.a = 1`, `delete p.a`, `x[k] = v`) writes the locations
of the reference, and an operation reading a reference reads its locations. Following
Slither's read/write sets, the base of a member access is read (`s.a = 1` reads s) but
the base of an index is not (`m[k] = 1` reads k, not m). Moving a storage reference
around reads nothing: re-pointing a pointer, returning it, passing it to a storage
parameter, and SSA merges.
"""

from collections.abc import Iterable, Mapping

from slither.analyses.access_path import AccessPath, AllocRoot, ParamRoot
from slither.analyses.storage_pointer.domain import (
    ANY,
    EMPTY,
    PathSet,
    export,
    normalize,
    substitute,
)
from slither.analyses.storage_pointer.propagation import (
    PointsToSolver,
    holds_pointer,
    is_reference_type,
    is_storage_pointer,
)
from slither.analyses.storage_pointer.results import (
    EMPTY_SUMMARY,
    CallInfo,
    FunctionPointsTo,
    FunctionSummary,
    StorageCall,
    storage_callee,
)
from slither.core.cfg.node import Node
from slither.core.declarations.function import Function
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations import (
    Assignment,
    Delete,
    Index,
    InternalDynamicCall,
    Length,
    Member,
    Operation,
    OperationWithLValue,
    Phi,
    PhiCallback,
    Return,
    Unpack,
)
from slither.slithir.utils.ssa_form import BlockParameter, ssa_sequence
from slither.slithir.variables import (
    LocalIRVariable,
    ReferenceVariable,
    StateIRVariable,
    TupleVariable,
)

_DEFINITIONS = (Index, Member, Length, Phi, PhiCallback)


def _by_variable(points_to: dict[object, PathSet]) -> dict[object, PathSet]:
    versions: dict[object, set[AccessPath]] = {}
    for variable, paths in points_to.items():
        base = getattr(variable, "non_ssa_version", None)
        if base is not None:
            versions.setdefault(base, set()).update(paths)
    return {base: normalize(paths) for base, paths in versions.items()}


def _shared(paths: Iterable[AccessPath]) -> PathSet:
    """Accesses a caller can see: not those to memory the function allocated itself."""
    return export(p for p in paths if not isinstance(p.root, AllocRoot))


class EffectCollector:
    """Reads, writes, calls and summary of a function whose points-to sets are solved."""

    def __init__(
        self, solver: PointsToSolver, summaries: Mapping[Function, FunctionSummary]
    ) -> None:
        self._solver = solver
        self._function = solver.function
        self._summaries = summaries
        self._dependencies = self._value_dependencies()
        self._write_dependencies: dict[ParamRoot, set[int]] = {}
        self._reads: dict[Node, set[AccessPath]] = {}
        self._writes: dict[Node, set[AccessPath]] = {}

    def run(self) -> FunctionPointsTo:
        info = FunctionPointsTo(self._function)
        for node in self._function.nodes:
            for ir in node.irs_ssa:
                self._collect_write(info, node, ir)
                self._collect_read(node, ir)
                self._collect_call(info, node, ir)
        info.ssa_calls = self._pair_calls()
        info.points_to = self._all_points_to()
        info.by_variable = _by_variable(info.points_to)
        info.node_reads = {node: normalize(paths) for node, paths in self._reads.items()}
        info.node_writes = {node: normalize(paths) for node, paths in self._writes.items()}
        info.summary = self._summarize(info)
        return info

    def _all_points_to(self) -> dict[object, PathSet]:
        """The solved sets, and those of the operands defined by no operation (state
        variables, parameters and locals at entry)."""
        points_to = dict(self._solver.points_to)
        for ir in self._solver.operations:
            for variable in ir.read:
                if variable not in points_to and isinstance(variable, Variable):
                    paths = self._solver.paths(variable)
                    if paths:
                        points_to[variable] = paths
        return points_to

    # region Value dependencies

    def _value_dependencies(self) -> dict[object, frozenset[int]]:
        """Indexes of the value parameters each SSA variable may depend on."""
        dependencies: dict[object, frozenset[int]] = {}
        parameters = {p: i for i, p in enumerate(self._function.parameters)}
        for version in self._function.parameters_ssa:
            index = parameters.get(version.non_ssa_version)
            if index is not None and not version.is_storage:
                dependencies[version] = frozenset({index})
        definitions: list[OperationWithLValue | BlockParameter] = [
            ir
            for node in self._function.nodes
            for ir in ssa_sequence(node)
            if isinstance(ir, BlockParameter)
            or (isinstance(ir, OperationWithLValue) and ir.lvalue is not None)
        ]
        changed = True
        while changed:
            changed = False
            for ir in definitions:
                changed = self._propagate_dependencies(ir, dependencies, parameters) or changed
        return dependencies

    def _propagate_dependencies(
        self,
        ir: OperationWithLValue | BlockParameter,
        dependencies: dict[object, frozenset[int]],
        parameters: Mapping[LocalVariable, int],
    ) -> bool:
        lvalue = ir.lvalue
        if isinstance(ir, Phi) and isinstance(lvalue, LocalIRVariable):
            index = parameters.get(lvalue.non_ssa_version)
            if index is not None and ir.node is self._function.entry_point:
                # Entry merge of the callers' arguments
                new = frozenset() if lvalue.is_storage else frozenset({index})
                current = dependencies.get(lvalue, frozenset())
                dependencies[lvalue] = current | new
                return not new <= current
        new = self._read_dependencies(ir, dependencies)
        current = dependencies.get(lvalue, frozenset())
        if new <= current:
            return False
        dependencies[lvalue] = current | new
        return True

    @staticmethod
    def _read_dependencies(
        ir: Operation | BlockParameter, dependencies: Mapping[object, frozenset[int]]
    ) -> frozenset[int]:
        result: frozenset[int] = frozenset()
        for read in ir.read:
            result |= dependencies.get(read, frozenset())
        return result

    def _add_write_dependencies(
        self, locations: Iterable[AccessPath], indexes: Iterable[int]
    ) -> None:
        indexes = set(indexes)
        if not indexes:
            return
        for location in locations:
            if isinstance(location.root, ParamRoot):
                self._write_dependencies.setdefault(location.root, set()).update(indexes)

    # endregion
    # region Accesses

    def _collect_write(self, info: FunctionPointsTo, node: Node, ir: Operation) -> None:
        if not isinstance(ir, OperationWithLValue) or isinstance(ir, _DEFINITIONS):
            return
        lvalue = ir.lvalue
        if isinstance(ir, Delete):
            written = self._solver.paths(ir.variable)
            self._writes.setdefault(node, set()).update(written)
            info.stores[ir] = written
            self._mark_written_through(info, node, ir.variable)
            return
        if holds_pointer(lvalue) or isinstance(lvalue, TupleVariable):
            if isinstance(lvalue, LocalIRVariable) and is_storage_pointer(lvalue):
                info.repointed.setdefault(node, set()).add(lvalue.non_ssa_version)
            return
        if not isinstance(lvalue, (ReferenceVariable, StateIRVariable)):
            return
        written = self._solver.paths(lvalue)
        self._writes.setdefault(node, set()).update(written)
        self._add_write_dependencies(written, self._read_dependencies(ir, self._dependencies))
        if isinstance(lvalue, ReferenceVariable):
            info.stores[ir] = written
            self._mark_written_through(info, node, lvalue)

    def _mark_written_through(self, info: FunctionPointsTo, node: Node, ref: object) -> None:
        origin = self._solver.origin(ref)
        if isinstance(origin, LocalIRVariable) and origin.is_storage:
            info.written_through.setdefault(node, set()).add(origin.non_ssa_version)

    def _collect_read(self, node: Node, ir: Operation) -> None:
        reads: set[AccessPath] = set()
        for candidate in self._read_candidates(ir):
            reads |= self._solver.paths(candidate)
        if reads:
            self._reads.setdefault(node, set()).update(reads)

    def _read_candidates(self, ir: Operation) -> list[object]:
        moves = isinstance(ir, (Assignment, Unpack)) and holds_pointer(ir.lvalue)
        if moves or isinstance(ir, (Phi, PhiCallback, Length)):
            return []
        if isinstance(ir, (Index, Member)):
            return [ir.variable_right if isinstance(ir, Index) else ir.variable_left]
        if isinstance(ir, Return):
            returns = self._function.returns
            return [
                value
                for index, value in enumerate(ir.values)
                if index >= len(returns) or not is_storage_pointer(returns[index])
            ]
        if isinstance(ir, StorageCall) and storage_callee(ir) is not None:
            return self._call_reads(ir)
        return list(ir.read)

    @staticmethod
    def _call_reads(ir: StorageCall) -> list[object]:
        """Arguments passed to value parameters (passing storage reads nothing)."""
        callee = storage_callee(ir)
        storage = [] if callee is None else [p.is_storage for p in callee.parameters]
        return [
            argument
            for index, argument in enumerate(ir.arguments)
            if index >= len(storage) or not storage[index]
        ]

    # endregion
    # region Calls

    def _collect_call(self, info: FunctionPointsTo, node: Node, ir: Operation) -> None:
        if isinstance(ir, InternalDynamicCall):
            self._collect_dynamic_call(node, ir)
            return
        callee = storage_callee(ir)
        if callee is None or not isinstance(ir, StorageCall):
            return
        binding = self._solver.binding(ir, callee)
        summary = self._callee_summary(callee)
        writes = substitute(summary.writes, binding)
        reads = substitute(summary.reads, binding)
        dependencies = self._call_write_dependencies(ir, summary, binding.pointers)
        info.calls[ir] = CallInfo(binding, writes, reads, dependencies)

    def _pair_calls(self) -> dict[Operation, Operation]:
        """Calls of node.irs with their SSA counterpart (SSA keeps the calls' order)."""
        pairs: dict[Operation, Operation] = {}
        for node in self._function.nodes:
            calls = [ir for ir in node.irs if isinstance(ir, StorageCall)]
            calls_ssa = [ir for ir in node.irs_ssa if isinstance(ir, StorageCall)]
            if len(calls) != len(calls_ssa):
                continue
            for ir, ssa in zip(calls, calls_ssa, strict=True):
                if ir.function == ssa.function:
                    pairs[ir] = ssa
        return pairs

    def _callee_summary(self, callee: Function) -> FunctionSummary:
        if callee.is_implemented and callee.nodes:
            return self._summaries.get(callee, EMPTY_SUMMARY)
        # Without a body, the callee may read and write whatever it receives
        received = frozenset(
            AccessPath(ParamRoot(callee, i), (), True)
            for i, p in enumerate(callee.parameters)
            if p.is_storage
        )
        returns = tuple(ANY if r.is_storage else EMPTY for r in callee.returns)
        return FunctionSummary(returns, received, received)

    def _call_write_dependencies(
        self, ir: StorageCall, summary: FunctionSummary, pointers: Mapping[int, PathSet]
    ) -> dict[AccessPath, frozenset[int]]:
        """Caller location -> indexes of the arguments of ir whose value the callee stores there"""
        result: dict[AccessPath, set[int]] = {}
        for root, indexes in summary.write_dependencies.items():
            locations = pointers.get(root.index, EMPTY)
            for location in locations:
                result.setdefault(location, set()).update(indexes)
            for index in indexes:
                if index < len(ir.arguments):
                    argument = ir.arguments[index]
                    self._add_write_dependencies(
                        locations, self._dependencies.get(argument, frozenset())
                    )
        return {location: frozenset(indexes) for location, indexes in result.items()}

    def _collect_dynamic_call(self, node: Node, ir: InternalDynamicCall) -> None:
        """The target of a call through a function pointer is unknown: assume it reads and
        writes every storage reference it receives."""
        for argument in ir.arguments:
            if isinstance(argument, Variable) and is_reference_type(argument.type):
                locations = self._solver.paths(argument)
                self._writes.setdefault(node, set()).update(locations)
                self._reads.setdefault(node, set()).update(locations)

    # endregion

    def _summarize(self, info: FunctionPointsTo) -> FunctionSummary:
        writes: set[AccessPath] = set()
        reads: set[AccessPath] = set()
        for paths in info.node_writes.values():
            writes |= paths
        for paths in info.node_reads.values():
            reads |= paths
        for call in info.calls.values():
            writes |= call.writes
            reads |= call.reads
        write_dependencies = {
            root: frozenset(indexes) for root, indexes in self._write_dependencies.items()
        }
        return FunctionSummary(
            self._return_paths(), _shared(writes), _shared(reads), write_dependencies
        )

    def _return_paths(self) -> tuple[PathSet, ...]:
        storage = [is_reference_type(variable.type) for variable in self._function.returns]
        if not any(storage):
            return ()
        result: list[set[AccessPath]] = [set() for _ in storage]
        for node in self._function.nodes:
            for ir in node.irs_ssa:
                if not isinstance(ir, Return):
                    continue
                for index, paths in enumerate(self._returned(ir)):
                    if index < len(result) and storage[index]:
                        result[index] |= paths
        return tuple(export(paths) for paths in result)

    def _returned(self, ir: Return) -> list[PathSet]:
        values = ir.values
        if len(values) == 1 and isinstance(values[0], TupleVariable):
            slots = self._solver.tuples.get(values[0], {})
            return [slots.get(i, EMPTY) for i in range(len(self._function.returns))]
        return [self._solver.paths(value) for value in values]
