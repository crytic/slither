"""
Data dependency transfer functions over SlithIR SSA for one function.

The state maps SSA variables to the set of values they may depend on (transitively),
and access paths to what the current transaction wrote there. Dependencies are
SlithIR variables or symbolic markers: `Formal` (a formal parameter, substituted by
callers) and `StorageRead` (storage content at transaction start, resolved over the
contract's functions). Fields and elements of tracked roots are kept apart, so
reading `s.y` does not depend on what was written to `s.x`.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from slither.analyses.access_path import (
    TOP,
    Top,
    AccessPath,
    Hashed,
    AllocRoot,
    AnyRoot,
    Const,
    Element,
    Field,
    LocalRoot,
    ParamRoot,
    PathMap,
    SlotRoot,
    StateRoot,
    state_path,
)
from slither.analyses.dataflow.markers import Formal, StorageRead
from slither.analyses.dataflow.slots import (
    constant_slot,
    has_hashed_storage,
    hash_input,
    hashed_site,
)
from slither.analyses.dataflow.graph import Direction
from slither.analyses.dataflow.interproc import has_body
from slither.analyses.dataflow.lattice import SetMap
from slither.analyses.storage_pointer import points_to_paths
from slither.analyses.storage_pointer.domain import map_keys
from slither.analyses.dataflow.ssa import (
    edge_bindings,
    parameter_versions,
    result_incoming,
)
from slither.core.cfg.node import Node
from slither.core.declarations import (
    Contract,
    Enum,
    SolidityFunction,
    SolidityVariable,
    SolidityVariableComposed,
    Structure,
)
from slither.core.declarations.function import Function
from slither.core.solidity_types.type import Type
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations import (
    Assignment,
    Delete,
    HighLevelCall,
    Index,
    LowLevelCall,
    Send,
    Transfer,
    Length,
    NewStructure,
    SolidityCall,
    InternalCall,
    InternalDynamicCall,
    LibraryCall,
    Member,
    SSAResult,
    Return,
    Unpack,
)
from slither.slithir.operations.operation import Operation
from slither.slithir.utils.ssa_form import BlockParameter, SSAStep, ssa_sequence
from slither.slithir.variables import (
    Constant,
    LocalIRVariable,
    ReferenceVariable,
    StateIRVariable,
    TupleVariable,
)
from slither.core.declarations.binding import inline_callee

if TYPE_CHECKING:
    from slither.analyses.dataflow.dependency import DependencyDriver

Source = (
    Variable | SolidityVariable | SolidityFunction | Contract | Enum | Structure | Function | Type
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
    ir: SSAStep
    kind: str


@dataclass
class Replay:
    """What the final pass over the fixpoint records for summaries and queries."""

    table: dict[Variable, Deps] = field(default_factory=dict)
    returns: list[Deps] = field(default_factory=list)
    exit_paths: dict[AccessPath, Deps] = field(default_factory=dict)
    call_sites: list[CallSite] = field(default_factory=list)
    edges: list[FlowEdge] = field(default_factory=list)
    # Per internal call: the callee and the storage this transaction wrote before the call,
    # which the callee's storage reads see
    entry_paths: list[tuple[Function, dict[AccessPath, Deps]]] = field(default_factory=list)


class Work:
    """Mutable copy of a state while a node's operations run."""

    def __init__(self, state: DepState) -> None:
        self.variables: dict[Variable, Deps] = dict(state.variables.mapping)
        # Indexed by root and first step: reads compare a path only with the paths that may
        # alias it (comparing with every path was most of the analysis time on Aave)
        self.paths: PathMap[Deps] = PathMap(state.paths.mapping)

    def freeze(self) -> DepState:
        return DepState(SetMap(self.variables), SetMap(self.paths.as_dict()))


class FunctionDependency:
    """Forward dependency analysis of one function, parametric in its formals."""

    def __init__(self, function: Function, driver: "DependencyDriver") -> None:
        self.function = function
        self.links = function.ssa_links
        self.driver = driver
        self.replay: Replay | None = None
        self._paths: dict[object, tuple[AccessPath, ...]] = {}
        # Per reference: the variables it was reached through (`a.b.c` reads a and a.b)
        self._bases: dict[object, Deps] = {}

    @property
    def direction(self) -> Direction:
        return Direction.FORWARD

    def boundary(self, root: Node) -> DepState:
        initial: dict[Variable, Deps] = {}
        for index, param in enumerate(parameter_versions(self.function)):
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
        for step in ssa_sequence(node, self.links):
            if isinstance(step, BlockParameter):
                self._block_parameter(step, work)
            elif isinstance(step, SSAResult):
                self._result(step, work)
            else:
                self._transfer_ir(node, step, work)
        if self.replay is not None and not node.sons:
            self._record_exit(work)
        return work.freeze()

    def _transfer_ir(self, node: Node, ir: Operation, work: Work) -> None:
        if isinstance(ir, (Index, Member, Length)):
            self._access(ir, work)
        elif isinstance(ir, Delete):
            self._delete(ir, work)
        elif isinstance(ir, NewStructure):
            self._new_structure(ir, ir.lvalue, work)
        elif isinstance(ir, Assignment) and self._copy_fields(ir, work):
            pass
        elif isinstance(ir, (InternalCall, LibraryCall)) and has_body(
            inline_callee(self.function, ir)
        ):
            self.driver.apply_call(self, ir, work)
        elif isinstance(ir, InternalDynamicCall) and self.driver.apply_dynamic_call(self, ir, work):
            pass
        elif isinstance(ir, Unpack):
            self._unpack(ir, work)
        elif isinstance(ir, Return):
            self._return(ir, work)
        elif isinstance(ir, SolidityCall) and ir.function.name in YUL_ACCESSES:
            self._yul_access(ir, work)
        elif self.driver.opaque_calls and _is_external_call(ir):
            self._opaque_call(ir, work)
        elif ir.lvalue is not None:
            deps = self.read_all(ir.read, work) | _environment(ir)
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
            for written in work.paths.aliasing(path):
                result |= work.paths[written]
            result |= _origin(path)
        return frozenset(result)

    def paths_of(self, var: object) -> tuple[AccessPath, ...]:
        """Access paths an SSA variable refers to (empty if it is not a reference).

        Storage and memory references come from the points-to analysis
        (slither.analyses.storage_pointer), keys coarsened to constants; a state variable
        is its own path and a tuple its own local root.
        """
        if isinstance(var, StateIRVariable):
            return (state_path(var.non_ssa_version),)
        if isinstance(var, TupleVariable):
            return (AccessPath(LocalRoot(var)),)
        known = self._paths.get(var)
        if known is None:
            pointed = points_to_paths(self.function, var)
            known = tuple(sorted({_coarse(p) for p in pointed}, key=str))
            self._paths[var] = known
        return known

    # endregion
    # region transfers

    def _block_parameter(self, param: BlockParameter, work: Work) -> None:
        """Joins are bound on the incoming edges (transfer_edge) and the function's parameters
        are formals (boundary); a state variable at entry depends on its incoming versions."""
        lvalue = param.lvalue
        if not param.is_entry:
            self.record(param, lvalue, work, param.read)
        elif isinstance(lvalue, LocalIRVariable):
            self.record(param, lvalue, work)
        else:
            incoming = [v for v in param.read if isinstance(v, Variable)]
            work.variables[lvalue] = self.read_all(incoming, work)
            self.record(param, lvalue, work, incoming)

    def _result(self, result: SSAResult, work: Work) -> None:
        """A weak update keeps what the previous version held, an alias update also what the
        pointer holds, and a state result what the callee (or any function) may leave."""
        incoming = result_incoming(result, self.links)
        work.variables[result.lvalue] = self.read_all(incoming, work)
        self.record(result, result.lvalue, work, incoming)

    def _access(self, ir: Index | Member | Length, work: Work) -> None:
        """A reference to a field, an element or the length (`x.length`, a location of its
        own: pushing elements does not make it depend on their values)."""
        base = ir.value if isinstance(ir, Length) else ir.variable_left
        lvalue = ir.lvalue
        paths = self.paths_of(lvalue)
        if paths:
            # The variables the access goes through, not what they hold elsewhere (fields and
            # elements are kept apart)
            extra: Deps = EMPTY
            if isinstance(base, SOURCE_TYPES):
                extra = frozenset({base}) | self._bases.get(base, EMPTY)
            self._bases[lvalue] = extra
            deps = self.read_paths(paths, work) | extra
            if any(isinstance(p.root, (AnyRoot, SlotRoot)) for p in paths):
                # Storage located by a computed slot: what is read depends on the slot
                deps |= work.variables.get(base, EMPTY)
        else:
            deps = self.operand(base, work)
        work.variables[lvalue] = deps
        loaded: list[AccessPath] = []
        if self.replay is not None and self.driver.record_flow:
            # The flow edges only: what the paths may load, in the order of work.paths
            aliasing = [set(work.paths.aliasing(p)) for p in paths]
            loaded = [w for w in work.paths for found in aliasing if w in found]
        self.record(ir, lvalue, work, [base, *paths, *loaded])

    def _opaque_call(self, ir: Operation, work: Work) -> None:
        """An external call whose results depend on nothing (DependencyDriver.opaque_calls).
        A Yul call or returndatacopy overwrites the memory it returns into: the arguments
        stored there before do not flow into the returndata."""
        if isinstance(ir, SolidityCall):
            work.paths.pop(ASSEMBLY_MEMORY, None)
        lvalue = ir.lvalue
        if lvalue is not None:
            self.assign(ir, lvalue, EMPTY, work)

    def _delete(self, ir: Delete, work: Work) -> None:
        """`delete x` stores the zero value in x's locations: it depends on nothing. The
        lvalue is the variable x belongs to, which keeps its other contents."""
        target = ir.variable
        paths = self.paths_of(target)
        if paths:
            self.write(paths, EMPTY, work)
        elif isinstance(target, Variable) and not isinstance(target, ReferenceVariable):
            work.variables[target] = EMPTY
            self._assign_root(ir, target, EMPTY, work)
        self.record(ir, ir.lvalue, work)

    def _new_structure(self, ir: NewStructure, lvalue: Variable, work: Work) -> None:
        """A struct literal: each field of the allocated struct holds its own argument."""
        deps = self.read_all(ir.read, work)
        work.variables[lvalue] = deps
        created = tuple(p for p in self.paths_of(lvalue) if _allocated_by(p, ir))
        fields = ir.structure.elems_ordered
        if created and len(fields) == len(ir.arguments):
            self.write(created, EMPTY, work)
            for elem, argument in zip(fields, ir.arguments, strict=True):
                name = elem.name
                assert name is not None, f"unnamed field of {ir.structure.canonical_name}"
                field_paths = tuple(path.extend(Field(name)) for path in created)
                self.write(field_paths, self.operand(argument, work), work)
        elif created:
            self.write(created, deps, work)
        self.record(ir, lvalue, work, list(ir.read))

    def _copy_fields(self, ir: Assignment, work: Work) -> bool:
        """`dst = src` with src a memory object whose fields were written in this function
        (a struct literal, fields set one by one): copy field by field, so reading a field
        of dst depends only on what that field holds. False if ir is not such a copy."""
        source = ir.rvalue
        lvalue = ir.lvalue
        if not isinstance(lvalue, (ReferenceVariable, StateIRVariable)):
            return False
        targets = self.paths_of(lvalue)
        sources = self.paths_of(source)
        if not targets or not sources:
            return False
        if not all(isinstance(path.root, AllocRoot) and not path.steps for path in sources):
            return False
        fields = [
            (written, deps)
            for written, deps in work.paths.items()
            for path in sources
            if path.is_prefix_of(written) and written != path
        ]
        if not fields:
            return False
        whole = frozenset({source}) if isinstance(source, Variable) else EMPTY
        for path in sources:
            whole |= work.paths.get(path, EMPTY)
        self.write(targets, whole, work)
        for written, deps in fields:
            relative = written.steps[len(sources[0].steps) :]
            self.write(tuple(t.extend_all(relative) for t in targets), deps, work)
        # The variable (and a reference's origin) holds the whole value, as for any store
        value = self.operand(source, work)
        work.variables[lvalue] = value
        if isinstance(lvalue, ReferenceVariable):
            origin = lvalue.points_to_origin
            if isinstance(origin, Variable) and not isinstance(origin, ReferenceVariable):
                self.store_through(origin, value, work)
        self.record(ir, lvalue, work, list(ir.read))
        return True

    def _yul_access(self, ir: SolidityCall, work: Work) -> None:
        """Assembly storage and memory words: `sstore`/`tstore` write a raw slot, which
        `sload`/`tload` read; `mstore` writes the memory assembly addresses (one location
        for all of it), which `mload` reads."""
        name = ir.function.name
        path = YUL_ACCESSES[name](ir.arguments)
        if isinstance(path.root, SlotRoot):
            path = AccessPath(SlotRoot(self._slot_key(ir.arguments[0]), path.root.transient))
        if name in YUL_STORES:
            deps = self.operand(ir.arguments[1], work)
            self.write((path,), deps, work)
            declared = self._declared_at(path)
            if declared:
                self.write(declared, deps, work, weak=True)
            return
        if ir.lvalue is not None:
            # A word holds every variable declared in its slot
            words = (path, *self._declared_at(path))
            deps = self.read_all(ir.read, work) | self.read_paths(words, work)
            work.variables[ir.lvalue] = deps
            self.record(ir, ir.lvalue, work, [*ir.read, path])

    def _slot_of(self, variable: StateVariable) -> int | None:
        contract = getattr(self.function, "contract", None)
        if not isinstance(contract, Contract):
            return None
        try:
            slot, _ = self.function.compilation_unit.storage_layout_of(contract, variable)
        except KeyError:
            return None
        return slot

    def _slot_key(self, slot: object) -> Const | Top | Hashed:
        """A slot operand: a constant (also folded from constant state variables), a state
        variable (`x.slot`, the slot of x), or a slot computed by keccak256 (a mapping or
        array element, an ERC-7201 namespace)."""
        if isinstance(slot, StateVariable):
            slot = slot.non_ssa_version
            if not slot.is_constant:
                number = self._slot_of(slot)
                return TOP if number is None else Const(number)
        number = constant_slot(slot, self.function)
        if number is not None:
            return Const(number)
        site = hashed_site(slot, self.function)
        if site is None:
            return _slot_key(slot)
        hashed = hash_input(site, self.function) if isinstance(site, SolidityCall) else None
        return Hashed(hashed if hashed is not None else site)

    def _declared_at(self, path: AccessPath) -> tuple[AccessPath, ...]:
        """The state variables a storage or transient slot may hold (all of them for an
        unknown slot, the ones with hashed storage for a hashed slot)."""
        root = path.root
        contract = getattr(self.function, "contract", None)
        if not isinstance(root, SlotRoot) or not isinstance(contract, Contract):
            return ()
        found: list[AccessPath] = []
        if root.transient:
            variables = contract.transient_variables_ordered
        else:
            variables = contract.storage_variables_ordered
        for variable in variables:
            if isinstance(root.slot, Hashed):
                # A hashed slot is never a declared variable's own slot, but may hold the
                # elements of a mapping or a dynamic array (computed by hand)
                if has_hashed_storage(variable.type):
                    found.append(state_path(variable))
                continue
            slot = self._slot_of(variable)
            if slot is None:
                continue
            if not isinstance(root.slot, Const) or root.slot.value == slot:
                found.append(state_path(variable))
        return tuple(found)

    def _unpack(self, ir: Unpack, work: Work) -> None:
        lvalue = ir.lvalue
        path = AccessPath(LocalRoot(ir.tuple)).extend(Element(Const(ir.index)))
        written = work.paths.get(path)
        deps = self.operand(ir.tuple, work) if written is None else written | {ir.tuple}
        # `(s.f, x) = g()` stores into s.f and `(stateVar, x) = g()` into stateVar
        self.assign(ir, lvalue, deps, work)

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
        elif lvalue.is_storage_pointer:
            return
        else:
            work.variables[lvalue] = deps
            self._assign_root(ir, lvalue, deps, work)
        self.record(ir, lvalue, work, list(ir.read))

    def _assign_root(self, ir: Operation, lvalue: Variable, deps: Deps, work: Work) -> None:
        """A state variable assigned as a whole, or memory allocated by ir with deps."""
        if isinstance(lvalue, StateIRVariable):
            self.write(self.paths_of(lvalue), deps, work)
            if _in_yul(ir):
                # `sstore(x.slot, w)` writes the word: the variables packed with x too
                key = self._slot_key(lvalue)
                packed = self._declared_at(AccessPath(SlotRoot(key)))
                self.write((AccessPath(SlotRoot(key)), *packed), deps, work, weak=True)
            return
        created = tuple(p for p in self.paths_of(lvalue) if _allocated_by(p, ir))
        if created:
            self.write(created, deps, work)

    def _store(self, lvalue: ReferenceVariable, deps: Deps, work: Work) -> None:
        work.variables[lvalue] = deps
        paths = self.paths_of(lvalue)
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
        self, ir: SSAStep, lvalue: Variable, work: Work, sources: Iterable[object] = ()
    ) -> None:
        replay = self.replay
        if replay is None:
            return
        replay.table[lvalue] = work.variables.get(lvalue, EMPTY)
        if not self.driver.record_flow:
            return
        for source in sources:
            if isinstance(source, AccessPath):
                replay.edges.append(FlowEdge(source, lvalue, ir, "load"))
            elif isinstance(source, Variable) and not isinstance(source, Constant):
                replay.edges.append(FlowEdge(source, lvalue, ir, "local"))
        paths = self.paths_of(lvalue) if isinstance(lvalue, ReferenceVariable) else ()
        if paths and not isinstance(ir, (Index, Member)):
            for path in paths:
                replay.edges.append(FlowEdge(lvalue, path, ir, "store"))

    def _record_exit(self, work: Work) -> None:
        replay = self.replay
        if replay is None:
            return
        for path, deps in work.paths.items():
            if isinstance(path.root, (StateRoot, ParamRoot, SlotRoot)):
                replay.exit_paths[path] = replay.exit_paths.get(path, EMPTY) | deps

    # endregion


# Yul builtins making an external call, or copying its returndata into memory
_YUL_CALLS = ("call(", "staticcall(", "delegatecall(", "callcode(", "returndatacopy(")


def _is_external_call(ir: Operation) -> bool:
    """A call into another contract (a public library call with a body is applied as a
    summary instead), or a Yul builtin making one or copying its returndata."""
    if isinstance(ir, SolidityCall):
        return ir.function.name.startswith(_YUL_CALLS)
    return isinstance(ir, (HighLevelCall, LowLevelCall, Send, Transfer))


# The memory assembly reads and writes by address (it may be any memory object)
ASSEMBLY_MEMORY = AccessPath(AllocRoot("<assembly memory>", "memory"))


def _slot_key(slot: object) -> Const | Top:
    if isinstance(slot, Constant):
        value = slot.value
        try:
            return Const(int(value, 0) if isinstance(value, str) else int(value))
        except (TypeError, ValueError):
            return TOP
    return TOP


Locate = Callable[[Sequence[object]], AccessPath]


def _raw_slot(transient: bool) -> Locate:
    return lambda args: AccessPath(SlotRoot(_slot_key(args[0]), transient))


YUL_ACCESSES: dict[str, Locate] = {
    "sstore(uint256,uint256)": _raw_slot(False),
    "sload(uint256)": _raw_slot(False),
    "tstore(uint256,uint256)": _raw_slot(True),
    "tload(uint256)": _raw_slot(True),
    "mstore(uint256,uint256)": lambda _args: ASSEMBLY_MEMORY,
    "mstore8(uint256,uint256)": lambda _args: ASSEMBLY_MEMORY,
    "mload(uint256)": lambda _args: ASSEMBLY_MEMORY,
}
YUL_STORES = {name for name in YUL_ACCESSES if "store" in name}


# Assembly builtins reading the transaction or the block, by the Solidity variable they read
YUL_ENVIRONMENT = {
    "calldataload(uint256)": "msg.data",
    "calldatasize()": "msg.data",
    "caller()": "msg.sender",
    "callvalue()": "msg.value",
    "origin()": "tx.origin",
    "gasprice()": "tx.gasprice",
    "timestamp()": "block.timestamp",
    "number()": "block.number",
    "coinbase()": "block.coinbase",
    "chainid()": "block.chainid",
}


def _environment(ir: Operation) -> Deps:
    if isinstance(ir, SolidityCall) and ir.function.name in YUL_ENVIRONMENT:
        return frozenset({SolidityVariableComposed(YUL_ENVIRONMENT[ir.function.name])})
    return EMPTY


def _in_yul(ir: Operation) -> bool:
    scope = getattr(ir.node, "scope", None)
    return bool(getattr(scope, "is_yul", False))


def is_storage(path: AccessPath) -> bool:
    root = path.root
    return isinstance(root, StateRoot) or (isinstance(root, SlotRoot) and not root.transient)


def _origin(path: AccessPath) -> Deps:
    root = path.root
    if isinstance(root, StateRoot) or (isinstance(root, SlotRoot) and not root.transient):
        return frozenset({StorageRead(path)})
    if isinstance(root, ParamRoot):
        return frozenset({Formal(root.function, root.index, path.steps)})
    return EMPTY


def _coarse(path: AccessPath) -> AccessPath:
    """Keys other than constants become unknown: symbolic keys name values of one frame."""
    return map_keys(path, lambda key: key if isinstance(key, Const) else TOP)


def _allocated_by(path: AccessPath, ir: Operation) -> bool:
    root = path.root
    if not isinstance(root, AllocRoot) or path.steps:
        return False
    site = root.site
    return site is ir or (isinstance(site, tuple) and bool(site) and site[0] is ir)
