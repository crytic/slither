"""
Intraprocedural storage pointer analysis.

A storage pointer is a storage-located local variable or parameter, a reference
variable (REF_n) derived from one, or a temporary/tuple holding a storage reference
returned by a call. Each pointer is mapped to the abstract storage locations it may
refer to, as access paths (slither.analyses.access_path) rooted at a state variable or
at the storage passed through a storage parameter of the analyzed function (ParamRoot).
The analysis is flow-insensitive and tracks whole roots: a pointer may refer to any
location assigned to it anywhere in the function, and `p.a` and `p.b` both refer to
the root of p.

Calls to internal functions, modifiers and library functions (internal ones are
inlined by solc, public/external ones are DELEGATECALLs that receive storage slots)
are modelled through the callee's FunctionSummary, with the callee's parameter roots
substituted by the locations of the caller's arguments.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from slither.analyses.access_path import AccessPath, ParamRoot, param_path, state_path
from slither.core.cfg.node import Node
from slither.core.declarations.function import Function
from slither.core.solidity_types import ArrayType, MappingType, UserDefinedType
from slither.core.declarations.structure import Structure
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations import (
    Assignment,
    Delete,
    Index,
    InternalCall,
    InternalDynamicCall,
    Length,
    LibraryCall,
    Member,
    Operation,
    OperationWithLValue,
    Return,
    Unpack,
)
from slither.slithir.variables import ReferenceVariable, TemporaryVariable, TupleVariable


# A state variable, or what a storage parameter of the analyzed function points to
StorageLocation = AccessPath
LocationSet = frozenset[StorageLocation]
StorageCall = InternalCall | LibraryCall


@dataclass(frozen=True)
class FunctionSummary:
    """
    What a function does to the storage it receives, in terms of its own parameter roots.

    returns: locations each return value may refer to (empty for non-storage returns)
    writes/reads: locations written/read by the function and, transitively, its callees
    write_dependencies: for each parameter root written, the indexes of the (non-storage)
        parameters whose value may be stored there
    """

    returns: tuple[LocationSet, ...] = ()
    writes: LocationSet = frozenset()
    reads: LocationSet = frozenset()
    write_dependencies: Mapping[ParamRoot, frozenset[int]] = field(default_factory=dict)


EMPTY_SUMMARY = FunctionSummary()


@dataclass
class FunctionPointerInfo:
    """Result of the intraprocedural analysis of one function"""

    function: Function
    summary: FunctionSummary = EMPTY_SUMMARY
    points_to: dict[Variable, LocationSet] = field(default_factory=dict)
    node_writes: dict[Node, set[StorageLocation]] = field(default_factory=lambda: defaultdict(set))
    node_reads: dict[Node, set[StorageLocation]] = field(default_factory=lambda: defaultdict(set))
    # Storage pointers written through (p.a = x) and re-pointed (p = s) at each node
    written_through: dict[Node, set[LocalVariable]] = field(
        default_factory=lambda: defaultdict(set)
    )
    repointed: dict[Node, set[LocalVariable]] = field(default_factory=lambda: defaultdict(set))
    # For each call: callee storage parameter index -> locations of the caller's argument
    call_arguments: dict[StorageCall, dict[int, LocationSet]] = field(default_factory=dict)
    call_writes: dict[StorageCall, LocationSet] = field(default_factory=dict)
    call_reads: dict[StorageCall, LocationSet] = field(default_factory=dict)
    # For each call: caller location -> indexes of the arguments whose value is stored there
    call_write_dependencies: dict[StorageCall, dict[StorageLocation, frozenset[int]]] = field(
        default_factory=dict
    )


def substitute(
    locations: Iterable[StorageLocation], arguments: Mapping[int, Iterable[StorageLocation]]
) -> set[StorageLocation]:
    """Replace the callee parameter roots in locations by the locations of the call arguments"""
    result: set[StorageLocation] = set()
    for location in locations:
        root = location.root
        if isinstance(root, ParamRoot):
            result |= {location.rebase(argument) for argument in arguments.get(root.index, ())}
        else:
            result.add(location)
    return result


def storage_callee(ir: Operation) -> Function | None:
    """The function called by ir if it can receive or return storage references"""
    if isinstance(ir, (InternalCall, LibraryCall)) and isinstance(ir.function, Function):
        return ir.function
    return None


def is_reference_type(variable_type: object) -> bool:
    if isinstance(variable_type, (ArrayType, MappingType)):
        return True
    return isinstance(variable_type, UserDefinedType) and isinstance(variable_type.type, Structure)


def is_storage_pointer(variable: object) -> bool:
    """A local variable or parameter located in storage"""
    return isinstance(variable, LocalVariable) and variable.is_storage


def _holds_pointer(variable: object) -> bool:
    """Assigning to these variables changes what they refer to rather than writing storage"""
    if is_storage_pointer(variable):
        return True
    return isinstance(variable, TemporaryVariable) and is_reference_type(variable.type)


class PointerAnalysis:
    """Flow-insensitive points-to analysis of the storage pointers of one function"""

    def __init__(self, function: Function, summaries: Mapping[Function, FunctionSummary]) -> None:
        self._function = function
        self._summaries = summaries
        self._points_to: dict[Variable, set[StorageLocation]] = defaultdict(set)
        self._tuples: dict[Variable, dict[int, set[StorageLocation]]] = defaultdict(
            lambda: defaultdict(set)
        )
        # Indexes of the non-storage parameters each variable may depend on
        self._dependencies: dict[Variable, set[int]] = defaultdict(set)
        self._write_dependencies: dict[ParamRoot, set[int]] = defaultdict(set)
        for index, parameter in enumerate(function.parameters):
            if parameter.is_storage:
                self._points_to[parameter].add(param_path(function, index))
            else:
                self._dependencies[parameter].add(index)

    def roots(self, variable: object) -> set[StorageLocation]:
        """Storage locations variable may refer to"""
        if isinstance(variable, StateVariable):
            if variable.is_constant or variable.is_immutable:
                return set()
            return {state_path(variable)}
        if isinstance(variable, Variable) and variable in self._points_to:
            return set(self._points_to[variable])
        return set()

    def run(self) -> FunctionPointerInfo:
        operations = [(node, ir) for node in self._function.nodes for ir in node.irs]
        changed = True
        while changed:
            changed = False
            for _, ir in operations:
                changed |= self._propagate(ir)
                changed |= self._propagate_dependencies(ir)

        info = FunctionPointerInfo(self._function)
        for node, ir in operations:
            self._collect_write(info, node, ir)
            self._collect_read(info, node, ir)
            self._collect_call(info, ir)

        info.points_to = {var: frozenset(locs) for var, locs in self._points_to.items() if locs}
        info.summary = self._summarize(info, operations)
        return info

    # region Pointer propagation

    def _join(self, variable: Variable | None, locations: set[StorageLocation]) -> bool:
        if variable is None or not locations:
            return False
        current = self._points_to[variable]
        if locations <= current:
            return False
        current |= locations
        return True

    def _propagate(self, ir: Operation) -> bool:
        if isinstance(ir, (Index, Member)):
            return self._join(ir.lvalue, self.roots(ir.variable_left))
        if isinstance(ir, Length):
            return self._join(ir.lvalue, self.roots(ir.value))
        if isinstance(ir, Assignment) and _holds_pointer(ir.lvalue):
            return self._join(ir.lvalue, self.roots(ir.rvalue))
        if isinstance(ir, Unpack) and _holds_pointer(ir.lvalue):
            return self._join(ir.lvalue, set(self._tuples[ir.tuple][ir.index]))
        callee = storage_callee(ir)
        if callee is not None and isinstance(ir, (InternalCall, LibraryCall)):
            return self._propagate_call_return(ir, callee)
        return False

    def _propagate_call_return(self, ir: StorageCall, callee: Function) -> bool:
        returns = self._summaries.get(callee, EMPTY_SUMMARY).returns
        lvalue = ir.lvalue
        if lvalue is None or not any(returns):
            return False
        arguments = self.call_arguments(ir, callee)
        if not isinstance(lvalue, TupleVariable):
            return self._join(lvalue, substitute(returns[0], arguments))
        changed = False
        slots = self._tuples[lvalue]
        for index, locations in enumerate(returns):
            new_locations = substitute(locations, arguments)
            changed |= not new_locations <= slots[index]
            slots[index] |= new_locations
        return changed

    def _propagate_dependencies(self, ir: Operation) -> bool:
        if not isinstance(ir, OperationWithLValue) or ir.lvalue is None:
            return False
        dependencies = self._read_dependencies(ir)
        current = self._dependencies[ir.lvalue]
        if dependencies <= current:
            return False
        current |= dependencies
        return True

    def _read_dependencies(self, ir: Operation) -> set[int]:
        dependencies: set[int] = set()
        for read in ir.read:
            if isinstance(read, Variable) and read in self._dependencies:
                dependencies |= self._dependencies[read]
        return dependencies

    def call_arguments(self, ir: StorageCall, callee: Function) -> dict[int, LocationSet]:
        """Locations of the arguments bound to the storage parameters of callee"""
        return {
            index: frozenset(self.roots(argument))
            for index, (parameter, argument) in enumerate(
                zip(callee.parameters, ir.arguments, strict=False)
            )
            if parameter.is_storage
        }

    # endregion
    # region Access collection

    def _collect_write(self, info: FunctionPointerInfo, node: Node, ir: Operation) -> None:
        if not isinstance(ir, OperationWithLValue) or isinstance(ir, (Index, Member, Length)):
            return
        lvalue = ir.lvalue
        if isinstance(ir, Delete):
            info.node_writes[node] |= self.roots(ir.variable)
            if isinstance(lvalue, LocalVariable) and is_storage_pointer(lvalue):
                info.written_through[node].add(lvalue)
            return
        if _holds_pointer(lvalue):
            if isinstance(lvalue, LocalVariable):
                info.repointed[node].add(lvalue)
            return
        written = self.roots(lvalue)
        info.node_writes[node] |= written
        self._add_write_dependencies(written, self._read_dependencies(ir))
        if isinstance(lvalue, ReferenceVariable):
            origin = lvalue.points_to_origin
            if isinstance(origin, LocalVariable) and is_storage_pointer(origin):
                info.written_through[node].add(origin)

    def _add_write_dependencies(
        self, locations: Iterable[StorageLocation], dependencies: set[int]
    ) -> None:
        if not dependencies:
            return
        for location in locations:
            if isinstance(location.root, ParamRoot):
                self._write_dependencies[location.root] |= dependencies

    def _collect_read(self, info: FunctionPointerInfo, node: Node, ir: Operation) -> None:
        for candidate in self._read_candidates(ir):
            info.node_reads[node] |= self.roots(candidate)

    def _read_candidates(self, ir: Operation) -> list[object]:
        """
        Variables whose storage ir reads. Mirrors Node._find_read_write_call (the base of an
        index is not read, only the key), except that moving a storage reference around
        (re-pointing, returning it, passing it to a storage parameter) reads no storage.
        """
        if isinstance(ir, Index):
            return [ir.variable_right]
        if isinstance(ir, Member):
            return [ir.variable_left]
        if isinstance(ir, (Assignment, Unpack)) and _holds_pointer(ir.lvalue):
            return []
        if isinstance(ir, Return):
            returns = self._function.returns
            return [
                value
                for index, value in enumerate(ir.values)
                if index >= len(returns) or not is_storage_pointer(returns[index])
            ]
        callee = storage_callee(ir)
        if callee is not None and isinstance(ir, (InternalCall, LibraryCall)):
            storage = [parameter.is_storage for parameter in callee.parameters]
            return [
                argument
                for index, argument in enumerate(ir.arguments)
                if index >= len(storage) or not storage[index]
            ]
        return list(ir.read)

    def _collect_call(self, info: FunctionPointerInfo, ir: Operation) -> None:
        if isinstance(ir, InternalDynamicCall):
            self._collect_dynamic_call(info, ir)
            return
        callee = storage_callee(ir)
        if callee is None or not isinstance(ir, (InternalCall, LibraryCall)):
            return
        arguments = self.call_arguments(ir, callee)
        summary = self._summaries.get(callee, EMPTY_SUMMARY)
        info.call_arguments[ir] = arguments
        info.call_writes[ir] = frozenset(substitute(summary.writes, arguments))
        info.call_reads[ir] = frozenset(substitute(summary.reads, arguments))
        info.call_write_dependencies[ir] = self._call_write_dependencies(ir, summary, arguments)

    def _call_write_dependencies(
        self, ir: StorageCall, summary: FunctionSummary, arguments: Mapping[int, LocationSet]
    ) -> dict[StorageLocation, frozenset[int]]:
        """Caller location -> indexes of the arguments of ir whose value the callee stores there"""
        result: dict[StorageLocation, set[int]] = defaultdict(set)
        for root, indexes in summary.write_dependencies.items():
            for location in arguments.get(root.index, frozenset()):
                result[location] |= indexes
            for index in indexes:
                if index < len(ir.arguments):
                    argument_dependencies = self._dependencies.get(ir.arguments[index], set())
                    self._add_write_dependencies(
                        arguments.get(root.index, ()), argument_dependencies
                    )
        return {location: frozenset(indexes) for location, indexes in result.items()}

    def _collect_dynamic_call(self, info: FunctionPointerInfo, ir: InternalDynamicCall) -> None:
        """
        The target of a call through an internal function pointer is unknown: assume it
        reads and writes every storage reference it receives
        """
        node = ir.node
        for argument in ir.arguments:
            if isinstance(argument, Variable) and is_reference_type(argument.type):
                locations = self.roots(argument)
                info.node_writes[node] |= locations
                info.node_reads[node] |= locations

    def _summarize(
        self, info: FunctionPointerInfo, operations: list[tuple[Node, Operation]]
    ) -> FunctionSummary:
        writes: set[StorageLocation] = set()
        reads: set[StorageLocation] = set()
        for locations in info.node_writes.values():
            writes |= locations
        for locations in info.node_reads.values():
            reads |= locations
        for locations in info.call_writes.values():
            writes |= locations
        for locations in info.call_reads.values():
            reads |= locations
        returns = self._return_locations([ir for _, ir in operations if isinstance(ir, Return)])
        write_dependencies = {
            root: frozenset(indexes) for root, indexes in self._write_dependencies.items()
        }
        return FunctionSummary(returns, frozenset(writes), frozenset(reads), write_dependencies)

    def _return_locations(self, returns: list[Return]) -> tuple[LocationSet, ...]:
        storage_returns = [is_storage_pointer(var) for var in self._function.returns]
        if not any(storage_returns):
            return ()
        result: list[set[StorageLocation]] = [set() for _ in storage_returns]
        for index, variable in enumerate(self._function.returns):
            if storage_returns[index]:
                result[index] |= self.roots(variable)
        for ir in returns:
            for index, locations in enumerate(self._returned_values(ir)):
                if index < len(result) and storage_returns[index]:
                    result[index] |= locations
        return tuple(frozenset(locations) for locations in result)

    def _returned_values(self, ir: Return) -> list[set[StorageLocation]]:
        values = ir.values
        if len(values) == 1 and isinstance(values[0], TupleVariable):
            slots = self._tuples[values[0]]
            return [set(slots[index]) for index in range(len(self._function.returns))]
        return [self.roots(value) for value in values]

    # endregion
