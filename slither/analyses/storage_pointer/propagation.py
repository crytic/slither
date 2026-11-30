"""
Points-to propagation of one function over its SSA form.

Every SSA variable has a single definition, so mapping each variable to the paths it
may refer to is flow-sensitive: `p = a; p.x = 1; p = b;` gives the two versions of p
different targets. The solver propagates sparsely along def-use chains (a worklist of
the operations reading a changed variable).

Sources of references:
- a state variable: its own path (constants and immutables are not storage);
- `x[k]`, `x.f`, `x.length` of a reference: the paths of x extended by the step;
- a storage parameter at entry: `ParamRoot`, which callers substitute;
- a storage local before any assignment (version 0): slot 0, where solc < 0.5 makes
  uninitialized storage pointers point;
- a constant slot (see below) is also each state variable the layout stores there;
- an internal or library call: the callee's summary, its parameters bound to the
  arguments (`domain.substitute`);
- memory: a parameter's argument (`ParamRoot`), else an allocation site (`AllocRoot`)
  (a memory reference stored into memory is returned by the loads of that location):
  a declaration without value, `new`, a literal, a copy of storage or calldata into a
  memory variable, decoded or encoded data, the memory a DELEGATECALL returns; assigning
  memory to a memory variable aliases it (Vyper always copies);
- a conversion between reference types (`string(b)` of a storage `bytes b`): the same
  storage;
- inline assembly `x.slot := v`, which SlithIR lowers to `x = v`: slot `v` when v is a
  constant, unknown storage (`ANY`) otherwise.

Block parameters join their arguments. The phis of a storage pointer
(a new version after a write through it or through an alias) keep the targets of the
previous version of the same variable.

Soundness completion (`complete=True`): a storage pointer left without target after
the fixpoint is defined by something the analysis does not model (e.g. assembly
arithmetic on `x.slot`) and becomes `ANY`.
"""

from collections import deque
from collections.abc import Iterable, Mapping

from slither.analyses.access_path import (
    ANY_ROOT,
    AllocRoot,
    ParamRoot,
    CALLER,
    LENGTH,
    AccessPath,
    Const,
    Element,
    Field,
    Key,
    Opaque,
    SlotRoot,
    Step,
    constant_key,
    param_path,
    state_path,
)
from slither.analyses.dataflow.ssa import entry_parameter_index, parameter_entry_versions
from slither.analyses.storage_pointer.domain import (
    ANY,
    EMPTY,
    CallBinding,
    PathSet,
    argument_key,
    extend,
    normalize,
    substitute,
)
from slither.analyses.storage_pointer.results import (
    EMPTY_SUMMARY,
    FunctionSummary,
    StorageCall,
    storage_callee,
)
from slither.core.declarations.contract import Contract
from slither.core.declarations.function import Function
from slither.core.declarations.solidity_variables import SolidityVariableComposed
from slither.core.declarations.structure import Structure
from slither.core.solidity_types import ArrayType, ElementaryType, MappingType, UserDefinedType
from slither.core.solidity_types.type import Type
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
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
    TypeConversion,
    Unpack,
)
from slither.slithir.variables import (
    Constant,
    LocalIRVariable,
    ReferenceVariable,
    StateIRVariable,
    TemporaryVariable,
    TupleVariable,
)
from slither.slithir.utils.ssa_form import BlockParameter, SSAStep, ssa_sequence
from slither.visitors.expression.constants_folding import ConstantFolding, NotConstant

# Where a storage pointer declared without value points (solc < 0.5)
UNINITIALIZED_SLOT = 0


def is_reference_type(variable_type: object) -> bool:
    if isinstance(variable_type, (ArrayType, MappingType)):
        return True
    if isinstance(variable_type, ElementaryType):
        return variable_type.is_dynamic
    return isinstance(variable_type, UserDefinedType) and isinstance(variable_type.type, Structure)


def is_storage_pointer(variable: object) -> bool:
    """A local variable or parameter located in storage."""
    return isinstance(variable, LocalVariable) and variable.is_storage


def is_memory_reference(variable: object) -> bool:
    """A local variable or parameter of a reference type in memory or calldata."""
    if not isinstance(variable, LocalVariable) or variable.is_storage:
        return False
    return variable.location != "reference_to_storage" and is_reference_type(variable.type)


def holds_pointer(variable: object) -> bool:
    """Assigning to these variables changes what they refer to rather than writing through."""
    if is_storage_pointer(variable) or is_memory_reference(variable):
        return True
    return isinstance(variable, TemporaryVariable) and is_reference_type(variable.type)


def is_memory_path(path: AccessPath, function: Function) -> bool:
    """The path denotes memory (an allocation, or a memory parameter of function)."""
    root = path.root
    if isinstance(root, AllocRoot):
        return True
    if isinstance(root, ParamRoot) and root.function is function:
        parameter = function.parameters[root.index]
        return is_memory_reference(parameter) and parameter.location != "calldata"
    return False


def _copies_arguments(callee: Function) -> bool:
    """A public library function, called by DELEGATECALL: memory crosses it ABI-encoded."""
    return callee.visibility in ("public", "external")


def allocation(site: object, label: str) -> PathSet:
    return frozenset({AccessPath(AllocRoot(site, label))})


def folded_constant(variable: StateVariable) -> int | None:
    """The integer value of a constant state variable, if it folds."""
    expression = variable.expression
    if not variable.is_constant or expression is None:
        return None
    try:
        value = ConstantFolding(expression, "uint256").result().converted_value
    except (NotConstant, ValueError, TypeError, AttributeError):
        return None
    if isinstance(value, bytes) and len(value) <= 32:
        # bytes32 slot constants (bytes32(uint256(2)), keccak256 namespaces)
        return int.from_bytes(value, "big")
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def variables_at_slot(contract: Contract, slot: int) -> list[StateVariable]:
    """State variables of contract whose storage starts at, or spans, slot."""
    unit = contract.compilation_unit
    found: list[StateVariable] = []
    for variable in contract.storage_variables_ordered:
        try:
            start, _ = unit.storage_layout_of(contract, variable)
        except KeyError:
            return []
        size, new_slot = (
            variable.type.storage_size if isinstance(variable.type, Type) else (32, True)
        )
        end = start + max(1, -(-size // 32)) if new_slot else start + 1
        if start <= slot < end:
            found.append(variable)
    return found


def _step(ir: Index | Member | Length, key: Key) -> Step:
    if isinstance(ir, Member):
        return Field(str(ir.variable_right))
    if isinstance(ir, Length):
        return LENGTH
    return Element(key)


class PointsToSolver:
    """Points-to sets of the SSA variables of one function."""

    def __init__(
        self,
        function: Function,
        summaries: Mapping[Function, FunctionSummary],
        complete: bool,
    ) -> None:
        self.function = function
        self._summaries = summaries
        self._complete = complete
        self._parameters = {p: i for i, p in enumerate(function.parameters)}
        self.points_to: dict[object, PathSet] = {}
        self.tuples: dict[object, dict[int, PathSet]] = {}
        # Reference -> the variable it was taken from (x for x[k], x.f, x.length)
        self.bases: dict[object, object] = {}
        self._keys: dict[object, Key] = {}
        self._seeded: set[object] = set()
        # Memory location -> the memory references stored there
        self._heap: dict[AccessPath, PathSet] = {}
        self._heap_changed = False
        self.operations: list[SSAStep] = [step for n in function.nodes for step in ssa_sequence(n)]
        self._seed_parameters()

    def _seed_parameters(self) -> None:
        entries = parameter_entry_versions(self.function)
        versions = [*entries, *self.function.parameters_ssa]
        for version in versions:
            if not isinstance(version, LocalIRVariable):
                continue
            index = self._parameters.get(version.non_ssa_version)
            if index is None:
                continue
            self._seeded.add(version)
            if version.is_storage or is_memory_reference(version):
                self.points_to[version] = frozenset({param_path(self.function, index)})
            else:
                self._keys[version] = argument_key(self.function, index)

    # region Queries

    def paths(self, variable: object) -> PathSet:
        """Storage locations variable may refer to."""
        known = self.points_to.get(variable)
        if known is not None:
            return known
        if isinstance(variable, StateVariable):
            base = variable.non_ssa_version if isinstance(variable, StateIRVariable) else variable
            if base.is_constant or base.is_immutable:
                return EMPTY
            return frozenset({state_path(base)})
        if isinstance(variable, LocalIRVariable) and variable.index == 0:
            return self._initial(variable)
        return EMPTY

    def _initial(self, variable: LocalIRVariable) -> PathSet:
        """A reference before any assignment: its argument; a storage pointer declared
        without value points to slot 0, a memory one to a zeroed object."""
        base = variable.non_ssa_version
        index = self._parameters.get(base)
        if not variable.is_storage and not is_memory_reference(variable):
            return EMPTY
        if index is not None:
            return frozenset({param_path(self.function, index)})
        if variable.is_storage:
            return self.slot_paths(UNINITIALIZED_SLOT)
        return allocation(base, str(base.name))

    def key(self, variable: object) -> Key:
        """Symbolic value of an index."""
        if isinstance(variable, Constant):
            return constant_key(variable.value)
        if isinstance(variable, SolidityVariableComposed) and variable.name == "msg.sender":
            return CALLER
        known = self._keys.get(variable)
        if known is not None:
            return known
        if isinstance(variable, StateIRVariable):
            value = folded_constant(variable.non_ssa_version)
            if value is not None:
                return Const(value)
        if isinstance(variable, LocalIRVariable) and variable.index == 0:
            index = self._parameters.get(variable.non_ssa_version)
            if index is not None:
                return argument_key(self.function, index)
        return Opaque(variable)

    def slot_paths(self, slot: int) -> PathSet:
        """Slot `slot`, and the state variables of the function's contract stored there."""
        paths = {AccessPath(SlotRoot(Const(slot)))}
        contract = getattr(self.function, "contract", None)
        if isinstance(contract, Contract):
            paths |= {state_path(v) for v in variables_at_slot(contract, slot)}
        return frozenset(paths)

    def binding(self, ir: StorageCall, callee: Function) -> CallBinding:
        pointers: dict[int, PathSet] = {}
        keys: dict[int, Key] = {}
        for index, (parameter, argument) in enumerate(
            zip(callee.parameters, ir.arguments, strict=False)
        ):
            if parameter.is_storage:
                pointers[index] = self.paths(argument)
            elif is_memory_reference(parameter):
                pointers[index] = (
                    allocation((ir, index), f"{callee.name}:{parameter.name}")
                    if _copies_arguments(callee)
                    else self.paths(argument)
                )
            else:
                keys[index] = self.key(argument)
        return CallBinding(callee, pointers, keys)

    def call_returns(self, ir: StorageCall, callee: Function) -> tuple[PathSet, ...]:
        """Paths each return value of the call may refer to, in this function's terms."""
        if not callee.is_implemented or not callee.nodes:
            return tuple(ANY if is_reference_type(r.type) else EMPTY for r in callee.returns)
        if _copies_arguments(callee):
            return self._decoded_returns(ir, callee)
        summary = self._summaries.get(callee, EMPTY_SUMMARY)
        binding = self.binding(ir, callee)
        return tuple(substitute(paths, binding) for paths in summary.returns)

    def _decoded_returns(self, ir: StorageCall, callee: Function) -> tuple[PathSet, ...]:
        """The memory a DELEGATECALL returns is decoded into fresh objects."""
        summary = self._summaries.get(callee, EMPTY_SUMMARY)
        binding = self.binding(ir, callee)
        returns: list[PathSet] = []
        for index, (variable, paths) in enumerate(
            zip(callee.returns, summary.returns, strict=False)
        ):
            if is_memory_reference(variable):
                returns.append(allocation((ir, index), f"{callee.name}:return{index}"))
            else:
                returns.append(substitute(paths, binding))
        return tuple(returns)

    def origin(self, reference: object) -> object:
        """The variable a chain of references was taken from."""
        seen: set[int] = set()
        while reference in self.bases and id(reference) not in seen:
            seen.add(id(reference))
            reference = self.bases[reference]
        return reference

    # endregion
    # region Solving

    def solve(self) -> None:
        users = self._users()
        everything = list(range(len(self.operations)))
        self._propagate(users, everything)
        while self._heap_changed:
            # References stored into memory reach the loads of the location
            self._heap_changed = False
            self._propagate(users, everything)
        while self._complete:
            pending = self._unresolved()
            if not pending:
                return
            for variable, paths in pending:
                self.points_to[variable] = paths
            self._propagate(users, [i for v, _ in pending for i in users.get(v, ())])

    def _users(self) -> dict[object, list[int]]:
        users: dict[object, list[int]] = {}
        for index, ir in enumerate(self.operations):
            for variable in ir.read:
                users.setdefault(variable, []).append(index)
        return users

    def _propagate(self, users: Mapping[object, list[int]], initial: list[int]) -> None:
        worklist = deque(initial)
        queued = set(initial)
        while worklist:
            index = worklist.popleft()
            queued.discard(index)
            for changed in self._apply(self.operations[index]):
                for user in users.get(changed, ()):
                    if user not in queued:
                        queued.add(user)
                        worklist.append(user)

    def _unresolved(self) -> list[tuple[object, PathSet]]:
        """References defined by something the analysis does not model: a storage pointer
        is unknown storage, a member of a non-reference (`type(C).creationCode`) new memory."""
        pending: list[tuple[object, PathSet]] = []
        for ir in self.operations:
            if isinstance(ir, BlockParameter):
                if self._unresolved_pointer(ir.lvalue):
                    pending.append((ir.lvalue, ANY))
                continue
            if not isinstance(ir, OperationWithLValue) or isinstance(ir, PhiCallback):
                continue
            lvalue = ir.lvalue
            if lvalue in self._seeded or self.points_to.get(lvalue, EMPTY):
                continue
            if is_storage_pointer(lvalue):
                pending.append((lvalue, ANY))
            elif isinstance(ir, (Index, Member)) and is_reference_type(
                getattr(lvalue, "type", None)
            ):
                pending.append((lvalue, allocation(ir, f"{self.function.name}:{lvalue}")))
            elif isinstance(ir, (StorageCall, InternalDynamicCall)):
                self._complete_call(ir)
        return pending

    def _complete_call(self, ir: StorageCall | InternalDynamicCall) -> None:
        """Storage returned by a call whose summary returns nothing (it never returns)."""
        callee = storage_callee(ir)
        lvalue = ir.lvalue
        if callee is None or lvalue is None:
            return
        storage = [r.is_storage for r in callee.returns]
        if isinstance(lvalue, TupleVariable):
            slots = self.tuples.setdefault(lvalue, {})
            for index, is_storage in enumerate(storage):
                if is_storage and not slots.get(index, EMPTY):
                    slots[index] = ANY
        elif storage and storage[0] and not self.points_to.get(lvalue, EMPTY):
            self.points_to[lvalue] = ANY

    def _join(self, variable: object, paths: PathSet) -> list[object]:
        if not paths:
            return []
        current = self.points_to.get(variable, EMPTY)
        joined = normalize(current | paths)
        if joined == current:
            return []
        self.points_to[variable] = joined
        return [variable]

    def _unresolved_pointer(self, lvalue: object) -> bool:
        if lvalue in self._seeded or self.points_to.get(lvalue, EMPTY):
            return False
        return is_storage_pointer(lvalue)

    def _apply(self, ir: SSAStep) -> list[object]:
        if isinstance(ir, BlockParameter):
            if ir.lvalue in self._seeded or not holds_pointer(ir.lvalue):
                return []
            return self._join(ir.lvalue, self._join_paths(ir.read))
        if not isinstance(ir, OperationWithLValue) or ir.lvalue is None:
            return []
        lvalue = ir.lvalue
        if isinstance(ir, StorageCall) and lvalue not in self._seeded:
            return self._apply_call(ir)
        if isinstance(lvalue, TupleVariable):
            return self._allocate_tuple(ir, lvalue)
        paths = None if lvalue in self._seeded else self._transfer(ir)
        return [] if paths is None else self._join(lvalue, paths)

    def _apply_call(self, ir: StorageCall) -> list[object]:
        callee = storage_callee(ir)
        lvalue = ir.lvalue
        if callee is None or lvalue is None:
            return []
        returns = tuple(self._with_stored(paths) for paths in self.call_returns(ir, callee))
        if not isinstance(lvalue, TupleVariable):
            return self._join(lvalue, returns[0]) if returns else []
        slots = self.tuples.setdefault(lvalue, {})
        changed = False
        for index, paths in enumerate(returns):
            joined = normalize(slots.get(index, EMPTY) | paths)
            changed = changed or joined != slots.get(index, EMPTY)
            slots[index] = joined
        return [lvalue] if changed else []

    def _allocate_tuple(self, ir: OperationWithLValue, lvalue: TupleVariable) -> list[object]:
        """The values of a tuple decoded or received from outside are fresh memory."""
        if lvalue in self.tuples or not isinstance(lvalue.type, list):
            return []
        self.tuples[lvalue] = {
            i: allocation((ir, i), f"{ir.node.function.name}:{lvalue}[{i}]")
            for i, t in enumerate(lvalue.type)
            if is_reference_type(t)
        }
        return [lvalue]

    def _transfer(self, ir: OperationWithLValue) -> PathSet | None:
        lvalue = ir.lvalue
        if isinstance(ir, (Index, Member, Length)):
            return self._reference(ir)
        if isinstance(ir, Assignment):
            return self._assignment(ir)
        if isinstance(ir, (Phi, Unpack)) and not isinstance(ir, PhiCallback):
            if not holds_pointer(lvalue):
                return None
            if isinstance(ir, Unpack):
                return self.tuples.get(ir.tuple, {}).get(ir.index, EMPTY)
            return self._merge(ir)
        return self._other(ir)

    def _reference(self, ir: Index | Member | Length) -> PathSet:
        base = ir.value if isinstance(ir, Length) else ir.variable_left
        self.bases[ir.lvalue] = base
        key = self.key(ir.variable_right) if isinstance(ir, Index) else Opaque(None)
        return self._with_stored(extend(self.paths(base), _step(ir, key)))

    def _with_stored(self, paths: PathSet) -> PathSet:
        """Locations, and the memory references stored at them."""
        if not self._heap:
            return paths
        stored = [self._heap[p] for p in self._heap if any(p.may_alias(q) for q in paths)]
        return normalize(paths.union(*stored))

    def _store(self, ir: Assignment) -> None:
        """A memory reference stored into memory (`a[0] = new uint[](1)`): loads of the
        location may return it."""
        stored = self.paths(ir.rvalue)
        if not stored or not is_reference_type(getattr(ir.rvalue, "type", None)):
            return
        for location in self.paths(ir.lvalue):
            if not is_memory_path(location, self.function):
                continue
            current = self._heap.get(location, EMPTY)
            joined = normalize(current | stored)
            if joined != current:
                self._heap[location] = joined
                self._heap_changed = True

    def _assignment(self, ir: Assignment) -> PathSet | None:
        lvalue = ir.lvalue
        if isinstance(lvalue, ReferenceVariable):
            self._store(ir)
            return None
        if is_storage_pointer(lvalue):
            return self._pointer_source(ir.rvalue)
        if is_memory_reference(lvalue):
            return self._memory_source(ir)
        if not holds_pointer(lvalue):
            return None
        if isinstance(ir.rvalue, Constant):
            # A literal (bytes, string) is new memory
            return allocation(ir, f"{self.function.name}:{lvalue}")
        return self.paths(ir.rvalue)

    def _other(self, ir: OperationWithLValue) -> PathSet | None:
        lvalue = ir.lvalue
        if isinstance(ir, Delete) and holds_pointer(lvalue):
            # delete p.f defines a new version of p, pointing where p did
            return self.paths(self.origin(ir.variable))
        if isinstance(ir, TypeConversion) and holds_pointer(lvalue):
            # string(b) of a storage bytes b is the same storage
            return self.paths(ir.variable)
        if isinstance(ir, InternalDynamicCall):
            return self._dynamic_call_returns(ir)
        return self._allocate(ir)

    def _allocate(self, ir: OperationWithLValue) -> PathSet | None:
        """Any other operation producing a reference creates it: `new`, a literal, an encoded
        or decoded value, the return data of an external call."""
        lvalue = ir.lvalue
        if not is_reference_type(getattr(lvalue, "type", None)) or is_storage_pointer(lvalue):
            return None
        if isinstance(ir, (Phi, PhiCallback, Unpack, Delete)):
            return None
        return allocation(ir, f"{ir.node.function.name}:{lvalue}")

    def _memory_source(self, ir: Assignment) -> PathSet:
        """`m = v` for a memory variable m: an alias of memory, a copy of storage or calldata.

        Vyper has no references: its assignments always copy."""
        source = self.paths(ir.rvalue)
        copy = allocation(ir, f"{self.function.name}:{ir.lvalue}")
        if self.function.compilation_unit.is_vyper:
            return copy
        aliased = {p for p in source if p.root is ANY_ROOT or is_memory_path(p, self.function)}
        if aliased == set(source) and source:
            return source
        return normalize(aliased | copy)

    def _merge(self, ir: Phi) -> PathSet:
        if entry_parameter_index(self.function, ir.node, ir) is not None:
            return EMPTY
        rvalues = list(ir.rvalues)
        lvalue = ir.lvalue
        assert isinstance(lvalue, LocalIRVariable)
        family = lvalue.non_ssa_version
        same = [
            r for r in rvalues if isinstance(r, LocalIRVariable) and r.non_ssa_version is family
        ]
        return self._join_paths(same or rvalues)

    def _join_paths(self, values: Iterable[object]) -> PathSet:
        joined: set[AccessPath] = set()
        for value in values:
            joined |= self.paths(value)
        return normalize(joined)

    def _pointer_source(self, rvalue: object) -> PathSet:
        """Targets of `p = rvalue` for a storage pointer p (or of `p.slot := rvalue`)."""
        if isinstance(rvalue, Constant):
            value = rvalue.value
            if isinstance(value, int) and not isinstance(value, bool):
                return self.slot_paths(value)
            return ANY
        if is_reference_type(getattr(rvalue, "type", None)):
            return self.paths(rvalue)
        # A value type: inline assembly assigned the pointer's slot
        if isinstance(rvalue, StateVariable):
            base = rvalue.non_ssa_version if isinstance(rvalue, StateIRVariable) else rvalue
            value = folded_constant(base)
            if value is not None:
                return self.slot_paths(value)
        return ANY

    def _dynamic_call_returns(self, ir: InternalDynamicCall) -> PathSet | None:
        """Storage returned through an internal function pointer: unknown."""
        returns = ir.function_type.return_values
        if len(returns) == 1 and is_reference_type(returns[0].type):
            return ANY
        return None

    # endregion
