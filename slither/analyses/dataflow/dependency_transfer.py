"""
Data dependency transfer functions over SlithIR SSA for one function.

The state maps SSA variables to the set of values they may depend on (transitively),
and access paths to what the current transaction wrote there. Dependencies are
SlithIR variables or symbolic markers: `Formal` (a formal parameter, substituted by
callers) and `StorageRead` (storage content at transaction start, resolved over the
contract's functions). Fields and elements of tracked roots are kept apart, so
reading `s.y` does not depend on what was written to `s.x`.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from slither.analyses.access_path import (
    ANY_ELEMENT,
    AccessPath,
    Const,
    Element,
    Field,
    LocalRoot,
    ParamRoot,
    StateRoot,
    Step,
    constant_key,
    param_path,
    state_path,
)
from slither.analyses.dataflow.markers import Formal, StorageRead
from slither.analyses.dataflow.graph import Direction
from slither.analyses.dataflow.lattice import SetMap
from slither.analyses.storage_pointer.storage_pointer import points_to
from slither.analyses.dataflow.ssa import (
    edge_bindings,
    entry_parameter_index,
    is_block_parameter,
    is_merge,
    parameter_entry_versions,
    phi_incoming,
)
from slither.core.cfg.node import Node
from slither.core.declarations import (
    Contract,
    Enum,
    SolidityFunction,
    SolidityVariable,
    Structure,
)
from slither.core.declarations.function import Function
from slither.core.declarations.solidity_import_placeholder import SolidityImportPlaceHolder
from slither.core.solidity_types.type import Type
from slither.core.solidity_types import ArrayType, ElementaryType, MappingType, UserDefinedType
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations import (
    Assignment,
    Index,
    InitArray,
    InternalCall,
    InternalDynamicCall,
    LibraryCall,
    Member,
    NewArray,
    NewStructure,
    OperationWithLValue,
    Phi,
    PhiCallback,
    Return,
    TypeConversion,
    Unpack,
)
from slither.slithir.operations.operation import Operation
from slither.slithir.variables import (
    Constant,
    LocalIRVariable,
    ReferenceVariable,
    StateIRVariable,
    TemporaryVariableSSA,
    TupleVariable,
)

if TYPE_CHECKING:
    from slither.analyses.dataflow.dependency import DependencyDriver

Source = (
    Variable
    | SolidityVariable
    | SolidityFunction
    | Contract
    | Enum
    | Structure
    | Function
    | Type
    | SolidityImportPlaceHolder
)
SOURCE_TYPES = (
    Variable,
    SolidityVariable,
    SolidityFunction,
    Contract,
    Enum,
    Structure,
    Function,
    Type,
    SolidityImportPlaceHolder,
)
Dep = Source | Formal | StorageRead
Deps = frozenset[Dep]
EMPTY: Deps = frozenset()


@dataclass(eq=True)
class DepState:
    """Dependencies of SSA variables and contents of access paths."""

    variables: SetMap[Variable, Dep] = field(default_factory=SetMap)
    paths: SetMap[AccessPath, Dep] = field(default_factory=SetMap)

    def join(self, other: "DepState") -> "DepState":
        return DepState(self.variables.join(other.variables), self.paths.join(other.paths))

    def leq(self, other: "DepState") -> bool:
        return self.variables.leq(other.variables) and self.paths.leq(other.paths)

    def widen(self, other: "DepState") -> "DepState":
        return self.join(other)


@dataclass(frozen=True)
class CallSite:
    """An internal call and how the callee's formals map to the caller's dependencies."""

    caller: Function
    ir: Operation
    callee: Function
    binding: dict[Formal, Deps]


@dataclass(frozen=True)
class FlowEdge:
    """`target` received data from `source` through `ir` (`kind`: local, call, return)."""

    source: Variable | AccessPath
    target: Variable | AccessPath
    ir: Operation
    kind: str


@dataclass
class Replay:
    """What the final pass over the fixpoint records for summaries and queries."""

    table: dict[Variable, Deps] = field(default_factory=dict)
    returns: list[Deps] = field(default_factory=list)
    exit_paths: dict[AccessPath, Deps] = field(default_factory=dict)
    call_sites: list[CallSite] = field(default_factory=list)
    edges: list[FlowEdge] = field(default_factory=list)
    definitions: dict[Variable, list[Operation]] = field(default_factory=dict)


class Work:
    """Mutable copy of a state while a node's operations run."""

    def __init__(self, state: DepState) -> None:
        self.variables: dict[Variable, Deps] = dict(state.variables.mapping)
        self.paths: dict[AccessPath, Deps] = dict(state.paths.mapping)

    def freeze(self) -> DepState:
        return DepState(SetMap(self.variables), SetMap(self.paths))


def _fresh_allocation(ir: Operation) -> bool:
    return isinstance(ir, (NewStructure, NewArray, InitArray))


def _local_root(var: object) -> LocalVariable | None:
    if isinstance(var, LocalIRVariable):
        return var.non_ssa_version
    return None


def untracked_roots(function: Function) -> set[LocalVariable]:
    """Memory locals that may alias another variable, so their fields are not tracked."""
    fresh: set[Variable] = set()
    untracked: set[LocalVariable] = set()
    for node in function.nodes:
        for ir in node.irs_ssa:
            if _fresh_allocation(ir) and isinstance(ir, OperationWithLValue) and ir.lvalue:
                fresh.add(ir.lvalue)
    for node in function.nodes:
        for ir in node.irs_ssa:
            untracked |= _aliasing_roots(ir, fresh)
    return untracked


def _aliasing_roots(ir: Operation, fresh: set[Variable]) -> set[LocalVariable]:
    """Roots that `ir` may make aliases of another reference."""
    if isinstance(ir, Assignment):
        roots: set[LocalVariable] = set()
        lroot = _local_root(ir.lvalue)
        rvalue = ir.rvalue
        if lroot is not None and not isinstance(rvalue, Constant) and rvalue not in fresh:
            roots.add(lroot)
        rroot = _local_root(rvalue)
        if rroot is not None and is_reference(rroot):
            roots.add(rroot)
        return roots
    opaque_call = isinstance(ir, (InternalCall, LibraryCall)) and not _has_body(ir.function)
    if opaque_call or isinstance(
        ir, (InitArray, NewStructure, TypeConversion, InternalDynamicCall)
    ):
        candidates = (_local_root(v) for v in ir.read)
        return {r for r in candidates if r is not None and is_reference(r)}
    return set()


def is_reference(var: Variable) -> bool:
    """True for variables whose fields or elements can be accessed (structs, arrays, ...)."""
    type_ = var.type
    if isinstance(type_, ElementaryType):
        return type_.is_dynamic
    return isinstance(type_, (ArrayType, MappingType, UserDefinedType))


def _has_body(function: object) -> bool:
    return isinstance(function, Function) and function.is_implemented and bool(function.nodes)


class FunctionDependency:
    """Forward dependency analysis of one function, parametric in its formals."""

    def __init__(self, function: Function, driver: "DependencyDriver") -> None:
        self.function = function
        self.driver = driver
        self.untracked = untracked_roots(function)
        self.reassigned = _reassigned_parameters(function)
        self.ref_paths: dict[Variable, tuple[AccessPath, ...]] = {}
        self.ptr_paths: dict[Variable, tuple[AccessPath, ...]] = {}
        self.replay: Replay | None = None
        self._fallback = False
        self._resolve_paths()

    def _resolve_paths(self) -> None:
        """Compute the paths of references and storage pointers before solving.

        In SSA each reference and pointer has one definition, so its paths do not depend
        on the program point; resolving them first keeps the transfer functions monotone
        and the fixpoint independent of the iteration order. Pointers that no
        assignment resolves fall back to the state variables Slither says they refer to.
        """
        irs = [ir for node in self.function.nodes for ir in node.irs_ssa]
        for fallback in (False, True):
            self._fallback = fallback
            changed = True
            while changed:
                changed = False
                for ir in irs:
                    changed = self._resolve(ir) or changed

    def _resolve(self, ir: Operation) -> bool:
        lvalue = ir.lvalue if isinstance(ir, OperationWithLValue) else None
        if lvalue is None or lvalue in self.ref_paths or lvalue in self.ptr_paths:
            return False
        if isinstance(ir, (Index, Member)):
            base = self.paths_of(ir.variable_left)
            if base:
                self.ref_paths[lvalue] = tuple(p.extend(_step(ir)) for p in base)
                return True
            return False
        if not isinstance(lvalue, LocalIRVariable) or not lvalue.is_storage:
            return False
        sources = phi_incoming(ir) if isinstance(ir, Phi) else []
        if isinstance(ir, Assignment):
            sources = [ir.rvalue]
        known = [self.paths_of(source) for source in sources]
        if not known or not all(known):
            return False
        self.ptr_paths[lvalue] = tuple(dict.fromkeys(p for paths in known for p in paths))
        return True

    @property
    def direction(self) -> Direction:
        return Direction.FORWARD

    def boundary(self, root: Node) -> DepState:
        initial: dict[Variable, Deps] = {}
        for index, param in enumerate(parameter_entry_versions(self.function)):
            if param is not None:
                initial[param] = frozenset({Formal(self.function, index)})
        return DepState(SetMap(initial), SetMap())

    def transfer_edge(self, source: Node, target: Node, state: DepState) -> DepState | None:
        """Bind the block parameters of `target` to the arguments `source` passes."""
        bindings = edge_bindings(source, target)
        if not bindings:
            return state
        work = Work(state)
        for param, arg in bindings:
            work.variables[param] = self.operand(arg, work)
        return work.freeze()

    def transfer_node(self, node: Node, state: DepState) -> DepState | None:
        work = Work(state)
        for ir in node.irs_ssa:
            self._transfer_ir(node, ir, work)
        if self.replay is not None and not node.sons:
            self._record_exit(work)
        return work.freeze()

    def _transfer_ir(self, node: Node, ir: Operation, work: Work) -> None:
        if isinstance(ir, (Phi, PhiCallback)):
            self._merge(node, ir, work)
        elif isinstance(ir, (Index, Member)):
            self._access(ir, work)
        elif isinstance(ir, (InternalCall, LibraryCall)) and _has_body(ir.function):
            self.driver.apply_call(self, ir, work)
        elif isinstance(ir, Unpack):
            self._unpack(ir, work)
        elif isinstance(ir, Return):
            self._return(ir, work)
        elif isinstance(ir, OperationWithLValue) and ir.lvalue is not None:
            deps = self.read_all(ir.read, work)
            self.assign(ir, ir.lvalue, deps, work)

    # region reads

    def operand(self, var: object, work: Work) -> Deps:
        """Dependencies contributed by reading `var` (including `var` itself)."""
        if not isinstance(var, SOURCE_TYPES) or isinstance(var, Constant):
            return EMPTY
        if not isinstance(var, Variable):
            return frozenset({var})
        deps = work.variables.get(var, EMPTY) | {var}
        paths = self.paths_of(var)
        if paths and not isinstance(var, ReferenceVariable):
            deps |= self.read_paths(tuple(AccessPath(p.root) for p in paths), work)
        return deps

    def read_all(self, reads: Iterable[object], work: Work) -> Deps:
        result: set[Dep] = set()
        for read in reads:
            result |= self.operand(read, work)
        return frozenset(result)

    def read_paths(self, paths: Iterable[AccessPath], work: Work) -> Deps:
        result: set[Dep] = set()
        for path in paths:
            for written, deps in work.paths.items():
                if path.may_alias(written):
                    result |= deps
            result |= _origin(path)
        return frozenset(result)

    def paths_of(self, var: object) -> tuple[AccessPath, ...]:
        """Access paths denoted by an SSA variable (empty if it is not tracked)."""
        if isinstance(var, ReferenceVariable):
            return self.ref_paths.get(var, ())
        if isinstance(var, StateIRVariable):
            return (state_path(var.non_ssa_version),)
        if isinstance(var, TupleVariable):
            return (AccessPath(LocalRoot(var)),)
        if isinstance(var, LocalIRVariable):
            return self._local_paths(var)
        if isinstance(var, TemporaryVariableSSA) and self._fallback:
            # A storage reference returned by a call
            targets = points_to(self.function, var.non_ssa_version)
            return tuple(AccessPath(StateRoot(t), (), True) for t in _by_name(targets))
        return ()

    def _local_paths(self, var: LocalIRVariable) -> tuple[AccessPath, ...]:
        root = var.non_ssa_version
        if not is_reference(root):
            return ()
        if root in self.function.parameters and root not in self.reassigned:
            index = self.function.parameters.index(root)
            return (param_path(self.function, index),)
        if var.is_storage:
            known = self.ptr_paths.get(var, ())
            if known or not self._fallback:
                return known
            targets = [t.non_ssa_version for t in var.refers_to if isinstance(t, StateIRVariable)]
            return tuple(AccessPath(StateRoot(t), (), True) for t in targets)
        # A reassigned parameter aliases the caller's argument before the new value
        if root in self.untracked or root in self.function.parameters:
            return ()
        return (AccessPath(LocalRoot(root)),)

    # endregion
    # region transfers

    def _merge(self, node: Node, ir: Phi | PhiCallback, work: Work) -> None:
        lvalue = ir.lvalue
        if lvalue is None:
            return
        index = entry_parameter_index(self.function, node, ir)
        if index is not None:
            work.variables[lvalue] = frozenset({Formal(self.function, index)})
            self.record(ir, lvalue, work)
            return
        incoming = phi_incoming(ir)
        if not is_block_parameter(ir):
            work.variables[lvalue] = self.read_all(incoming, work)
        self.record(ir, lvalue, work, incoming)

    def _access(self, ir: Index | Member, work: Work) -> None:
        base = ir.variable_left
        lvalue = ir.lvalue
        if lvalue is None:
            return
        paths = self.ref_paths.get(lvalue, ())
        if paths:
            extra: Deps = frozenset({base}) if isinstance(base, SOURCE_TYPES) else EMPTY
            deps = self.read_paths(paths, work) | extra
        else:
            deps = self.operand(base, work)
        work.variables[lvalue] = deps
        loaded = [w for w in work.paths for p in self.ref_paths.get(lvalue, ()) if p.may_alias(w)]
        self.record(ir, lvalue, work, [base, *self.ref_paths.get(lvalue, ()), *loaded])

    def _unpack(self, ir: Unpack, work: Work) -> None:
        lvalue = ir.lvalue
        if lvalue is None:
            return
        path = AccessPath(LocalRoot(ir.tuple)).extend(Element(Const(ir.index)))
        written = work.paths.get(path)
        deps = self.operand(ir.tuple, work) if written is None else written | {ir.tuple}
        work.variables[lvalue] = deps
        self.record(ir, lvalue, work, [ir.tuple])

    def _return(self, ir: Return, work: Work) -> None:
        if self.replay is None:
            return
        values = ir.values
        returns = self.replay.returns
        while len(returns) < len(values):
            returns.append(EMPTY)
        for position, value in enumerate(values):
            returns[position] = returns[position] | self.operand(value, work)

    def assign(self, ir: Operation, lvalue: Variable, deps: Deps, work: Work) -> None:
        """Bind `lvalue` to `deps`, storing through it if it is a reference."""
        if isinstance(lvalue, ReferenceVariable):
            self._store(lvalue, deps, work)
        elif isinstance(lvalue, LocalIRVariable) and lvalue.is_storage:
            return
        else:
            work.variables[lvalue] = deps
            self._assign_root(lvalue, deps, work)
        self.record(ir, lvalue, work, list(ir.read))

    def _assign_root(self, lvalue: Variable, deps: Deps, work: Work) -> None:
        if isinstance(lvalue, (StateIRVariable, LocalIRVariable)):
            paths = self.paths_of(lvalue)
            if paths and len(paths) == 1 and not paths[0].steps:
                self.write(paths, deps, work)

    def _store(self, lvalue: ReferenceVariable, deps: Deps, work: Work) -> None:
        work.variables[lvalue] = deps
        paths = self.ref_paths.get(lvalue, ())
        if paths:
            self.write(paths, deps, work)
        origin = lvalue.points_to_origin
        if isinstance(origin, Variable) and not isinstance(origin, ReferenceVariable):
            self.store_through(origin, deps, work)

    def store_through(self, var: Variable, deps: Deps, work: Work) -> None:
        """Add `deps` to `var`, which a store through a reference to it modified."""
        work.variables[var] = work.variables.get(var, EMPTY) | deps
        if self.replay is not None:
            table = self.replay.table
            table[var] = table.get(var, EMPTY) | work.variables[var]

    def write(
        self, paths: tuple[AccessPath, ...], deps: Deps, work: Work, weak: bool = False
    ) -> None:
        """Strong update for a single precise path, weak update otherwise."""
        if not weak and len(paths) == 1 and paths[0].is_precise:
            path = paths[0]
            for written in [w for w in work.paths if path.is_prefix_of(w)]:
                del work.paths[written]
            work.paths[path] = deps
            return
        for path in paths:
            work.paths[path] = work.paths.get(path, EMPTY) | deps

    # endregion
    # region recording

    def record(
        self, ir: Operation, lvalue: Variable, work: Work, sources: Iterable[object] = ()
    ) -> None:
        replay = self.replay
        if replay is None:
            return
        replay.table[lvalue] = work.variables.get(lvalue, EMPTY)
        replay.definitions.setdefault(lvalue, []).append(ir)
        for source in sources:
            if isinstance(source, AccessPath):
                replay.edges.append(FlowEdge(source, lvalue, ir, "load"))
            elif isinstance(source, Variable) and not isinstance(source, Constant):
                replay.edges.append(FlowEdge(source, lvalue, ir, "local"))
        paths = self.ref_paths.get(lvalue, ()) if isinstance(lvalue, ReferenceVariable) else ()
        if paths and not isinstance(ir, (Index, Member)):
            for path in paths:
                replay.edges.append(FlowEdge(lvalue, path, ir, "store"))

    def _record_exit(self, work: Work) -> None:
        replay = self.replay
        if replay is None:
            return
        for path, deps in work.paths.items():
            if isinstance(path.root, (StateRoot, ParamRoot)):
                replay.exit_paths[path] = replay.exit_paths.get(path, EMPTY) | deps

    # endregion


def _origin(path: AccessPath) -> Deps:
    root = path.root
    if isinstance(root, StateRoot):
        return frozenset({StorageRead(path)})
    if isinstance(root, ParamRoot):
        return frozenset({Formal(root.function, root.index, path.steps)})
    return EMPTY


def _by_name(variables: Iterable[StateVariable]) -> list[StateVariable]:
    return sorted(variables, key=lambda v: v.canonical_name)


def _step(ir: Index | Member) -> Step:
    if isinstance(ir, Member):
        return Field(str(ir.variable_right))
    index = ir.variable_right
    if isinstance(index, Constant):
        return Element(constant_key(index.value))
    return ANY_ELEMENT


def _reassigned_parameters(function: Function) -> set[Variable]:
    """Parameters that receive a new value in the body (their root is no longer the formal)."""
    params = set(function.parameters)
    result: set[Variable] = set()
    for node in function.nodes:
        for ir in node.irs_ssa:
            if is_merge(ir) or not isinstance(ir, OperationWithLValue):
                continue
            lvalue = ir.lvalue
            if isinstance(lvalue, LocalIRVariable) and lvalue.non_ssa_version in params:
                result.add(lvalue.non_ssa_version)
    return result
