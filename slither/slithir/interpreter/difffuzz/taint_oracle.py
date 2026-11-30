"""The SlithIR interpreter as a soundness oracle for data dependency and taint.

`TaintOracle` runs the SSA form with dynamic taint tracking: every value carries the set of
sources it was computed from, and after each operation the oracle checks that the variable it
defines depends, in the analysis, on each of those sources.

Sources: the parameters of the running function (callers' arguments flow into them), Solidity
variables (`msg.sender`, `block.timestamp`, ...), state variables (the variable read) and the
results of external calls (the temporary the call defines).

Labels propagate along explicit data flows, as data dependency defines them
(`slither.analyses.data_dependency`):

- an operation's result carries the labels of every operand it reads (`a + b`, conversions,
  `keccak256(x)`, `abi.encode(x)`), except the index of `a[i]`, an address flow;
- an internal or library call passes its arguments' labels to the callee's parameters and the
  returned values' labels to its result; block arguments and phis carry their incoming value's;
- a scalar written in storage keeps its labels in a shadow of each account's storage, by slot
  and offset, across transactions; one written in a memory array or struct, in a shadow of that
  element. Reading `s.x` or `m[k]` carries the labels written there, and the state variable `s`.

Checked properties, for every variable an operation defines (and the state variable a write
through a storage reference reaches) in the SSA form:

- `is_dependent` (non-SSA) and the SSA dependencies (`get_dependencies_ssa`, up to SSA version)
  report each label, in the function's context for the labels of that function (its parameters
  and external call results) and the global ones (state and Solidity variables), and in the
  contract's context for every label (also the arguments of callers and the writes of other
  transactions);
- `is_tainted` and `is_tainted_ssa` hold, in the same contexts, when a label is a parameter of a
  public or external function or a generic taint source (msg.sender, msg.value, ...).

The label of a parameter bound to a caller's argument (an internal call, Yul functions
included) is checked while its call runs, in the call and its callees: after the call returns,
the value it labels is the caller's argument, whose own labels the value also carries. The
parameters of entry points stay sources across transactions.

Out of scope (labels are dropped, so the oracle under-approximates the flows that happened):
implicit flows through branch conditions, which data dependency does not model (counted as the
`implicit` and `implicit-reported` metrics), address flows (the index of `a[i]`), flows into an
external call's callee (its parameters start with their own label only) and out of it (the
result is its own source), and flows through aggregate copies (a struct or array copied between
storage and memory, or into a memory element).

Precision: over each variable the run defined, `reported` counts the sources the analysis gives
it in its function's context (parameters of the function, state and Solidity variables) and
`unobserved` those no run carried.
"""

import itertools
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from slither.analyses.data_dependency.data_dependency import (
    GENERIC_TAINT,
    KEY_INPUT,
    convert_variable_to_non_ssa,
    get_dependencies,
    get_dependencies_ssa,
    is_dependent,
    is_tainted,
    is_tainted_ssa,
)
from slither.core.cfg.node import Node
from slither.core.declarations import (
    Contract,
    Function,
    SolidityVariable,
    SolidityVariableComposed,
)
from slither.core.declarations.function_contract import FunctionContract
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.slithir.interpreter.difffuzz.harness import BLOCK
from slither.slithir.interpreter.difffuzz.oracle import OracleReport, Violation
from slither.slithir.interpreter.errors import InterpreterError
from slither.slithir.interpreter.frame import Frame, MemoryLocation, StorageLocation
from slither.slithir.interpreter.interpreter import Interpreter
from slither.slithir.interpreter.machine import ContractInstance, Message, TxResult
from slither.slithir.interpreter.memory import Memory
from slither.slithir.interpreter.yul import memory_of, read_word
from slither.slithir.interpreter.ssa import version_key
from slither.slithir.interpreter.storage import Storage
from slither.slithir.interpreter.types import is_value_type
from slither.slithir.interpreter.values import StorageRef, Value
from slither.slithir.interpreter.vyper.storage import VyperStorage
from slither.slithir.operations import (
    Assignment,
    Binary,
    BlockArgumentPhi,
    Condition,
    HighLevelCall,
    Index,
    InternalCall,
    InternalDynamicCall,
    Length,
    LibraryCall,
    LowLevelCall,
    Member,
    NewContract,
    Operation,
    OperationWithLValue,
    Phi,
    PhiCallback,
    Return,
    Send,
    SolidityCall,
    Transfer,
    TypeConversion,
    Unary,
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

# A source: a parameter, a state or Solidity variable, the result of an external call
Source = Variable | SolidityVariable


@dataclass(frozen=True)
class Flow:
    """A source a value was computed from."""

    source: Source
    # The activation (call) that read the source
    activation: int
    # The value went through storage: a flow of the contract, not of one function's run
    stored: bool = False
    # A parameter bound to an argument of a caller of the same transaction
    argument: bool = False


Labels = frozenset[Flow]
EMPTY: Labels = frozenset()
# Tuples carry the labels of each element
Shadow = Labels | tuple[Labels, ...]
UNION_OPERATIONS = (Assignment, Binary, Unary, TypeConversion, SolidityCall)
# The Solidity variable each environment builtin of assembly reads
YUL_ENVIRONMENT: dict[str, SolidityVariable] = {
    "caller()": SolidityVariableComposed("msg.sender"),
    "callvalue()": SolidityVariableComposed("msg.value"),
    "calldataload(uint256)": SolidityVariableComposed("msg.data"),
    "calldatasize()": SolidityVariableComposed("msg.data"),
    "origin()": SolidityVariableComposed("tx.origin"),
    "gasprice()": SolidityVariableComposed("tx.gasprice"),
    "timestamp()": SolidityVariableComposed("block.timestamp"),
    "number()": SolidityVariableComposed("block.number"),
    "coinbase()": SolidityVariableComposed("block.coinbase"),
    "chainid()": SolidityVariableComposed("block.chainid"),
    "address()": SolidityVariable("this"),
}
MEMORY_WRITES = {
    "mstore(uint256,uint256)",
    "mstore8(uint256,uint256)",
    "mcopy(uint256,uint256,uint256)",
    "calldatacopy(uint256,uint256,uint256)",
    "codecopy(uint256,uint256,uint256)",
    "extcodecopy(uint256,uint256,uint256,uint256)",
    "returndatacopy(uint256,uint256,uint256)",
    "call(uint256,uint256,uint256,uint256,uint256,uint256,uint256)",
    "staticcall(uint256,uint256,uint256,uint256,uint256,uint256)",
    "delegatecall(uint256,uint256,uint256,uint256,uint256,uint256)",
}
EXTERNAL_CALLS = (HighLevelCall, LowLevelCall, NewContract, Send, Transfer)
INTERNAL_CALLS = (InternalCall, LibraryCall, InternalDynamicCall)


def flat(shadow: Shadow) -> Labels:
    if isinstance(shadow, tuple):
        return EMPTY.union(*shadow)
    return shadow


def _scalar(value: Value) -> bool:
    return isinstance(value, (int, bool, bytes))


# The labels of a storage word or scalar: labels, the word they describe and the transaction
Entry = tuple[Labels, int, int]
# The whole word, written by assembly (sstore, tstore or `x.slot := w`)
WORD = -1


class ShadowStorage(Storage):
    """Storage keeping the labels of each scalar written, by slot and offset, and of each word
    assembly stores.

    An entry describes the word it was recorded with (and, in transient storage, its
    transaction): once the word changes (another write, a revert, the end of a transaction),
    its labels no longer apply, so labels never outlive the value they describe.
    """

    labels: dict[tuple[bool, int], dict[int, Entry]]
    # The labels of what is being written (set by the oracle around each operation)
    writing: Labels
    # The transaction running, for transient storage
    epoch: int
    _typed_write: bool

    @property  # type: ignore[override]
    def words(self) -> dict[int, int]:
        return self._words

    @words.setter
    def words(self, words: dict[int, int]) -> None:
        self._words = words
        self.labels = {}

    def store(self, slot: int, word: int, transient: bool = False) -> None:
        super().store(slot, word, transient)
        key = (transient, slot)
        self.labels.pop(key, None)
        if self.writing and not self._typed_write:
            self.labels[key] = {
                WORD: (_stored(self.writing), self.load(slot, transient), self.epoch)
            }

    def write_value(self, ref: StorageRef, value: Value) -> None:
        self._typed_write = True
        try:
            super().write_value(ref, value)
        finally:
            self._typed_write = False
        if self.writing:
            word = self.load(ref.slot, ref.transient)
            entry = (_stored(self.writing), word, self.epoch)
            self.labels.setdefault((ref.transient, ref.slot), {})[ref.offset] = entry

    def _valid(self, transient: bool, slot: int) -> dict[int, Entry]:
        entries = self.labels.get((transient, slot), {})
        word = self.load(slot, transient)
        return {
            offset: entry
            for offset, entry in entries.items()
            if entry[1] == word and (not transient or entry[2] == self.epoch)
        }

    def labels_of(self, ref: StorageRef) -> Labels:
        """The labels of the scalar at `ref` (written there, or as part of a word)."""
        if not is_value_type(ref.type):
            return EMPTY
        entries = self._valid(ref.transient, ref.slot)
        entry = entries.get(ref.offset) or entries.get(WORD)
        return entry[0] if entry is not None else EMPTY

    def word_labels(self, slot: int, transient: bool) -> Labels:
        """The labels of the whole word (`sload`, `tload`)."""
        return EMPTY.union(*(entry[0] for entry in self._valid(transient, slot).values()))


def _stored(labels: Labels) -> Labels:
    return frozenset(replace(flow, stored=True) for flow in labels)


class ShadowVyperStorage(ShadowStorage, VyperStorage):
    """The shadow of a Vyper account's storage."""


def _shadow_storage(storage: Storage) -> ShadowStorage:
    """A copy of `storage` (not yet shared) that keeps labels."""
    if isinstance(storage, ShadowStorage):
        return storage
    kind = ShadowVyperStorage if isinstance(storage, VyperStorage) else ShadowStorage
    shadow = kind.__new__(kind)
    state = dict(storage.__dict__)
    words = state.pop("words")
    shadow.__dict__.update(state)
    shadow.words = words
    shadow.writing = EMPTY
    shadow.epoch = 0
    shadow._typed_write = False
    return shadow


def _owner(label: Source) -> Function | None:
    """The function a label is local to; None for state and Solidity variables."""
    if isinstance(label, LocalVariable):
        return label.function
    if isinstance(label, TemporaryVariable):
        return label.node.function
    return None


def _contract_of(function: Function) -> Contract | None:
    return function.contract if isinstance(function, FunctionContract) else None


class TaintOracle(Interpreter):
    """An SSA interpreter tracking the sources of values and checking data dependency."""

    def __init__(self, contract: Contract) -> None:
        super().__init__(contract.compilation_unit, BLOCK, ssa=True)
        self.report = OracleReport(contract.name)
        self.inputs: set[Source] = set(contract.compilation_unit.context.get(KEY_INPUT, ()))
        self.inputs |= GENERIC_TAINT
        self._frames: dict[Frame, dict[object, Shadow]] = {}
        self._activations: dict[Frame, int] = {}
        self._next_activation = itertools.count(1)
        # Activations running (on the call stack)
        self._active: set[int] = set()
        self._arguments: dict[Frame, list[Labels]] = {}
        self._control: dict[Frame, Labels] = {}
        self._returned: dict[Frame, list[Labels]] = {}
        self._pending: list[Labels] | None = None
        self._results: list[Labels] = []
        # Memory elements: id of the container -> (container, key -> labels)
        self._memory: dict[int, tuple[object, dict[object, Labels]]] = {}
        # Words assembly stored in memory: (id of the memory, address) -> (labels, word, memory)
        self._words: dict[tuple[int, int], tuple[Labels, bytes, Memory]] = {}
        self._epoch = 0
        self._verdicts: dict[tuple[object, ...], bool] = {}
        # Per function and variable: the labels its definitions carried
        self._observed: dict[tuple[Function, Variable], set[Source]] = {}

    # region Interpreter hooks

    def transact(self, sender: int, to: int, data: bytes, value: int = 0) -> TxResult:
        self._new_transaction()
        return super().transact(sender, to, data, value)

    def deploy(
        self,
        contract: Contract,
        sender: int,
        address: int | None = None,
        args_data: bytes = b"",
        value: int = 0,
    ) -> tuple[TxResult, int]:
        self._new_transaction()
        return super().deploy(contract, sender, address, args_data, value)

    def _new_transaction(self) -> None:
        """Transient storage starts empty: its labels of earlier transactions no longer apply."""
        self._epoch += 1
        for instance in self.world.instances.values():
            if isinstance(instance.storage, ShadowStorage):
                instance.storage.epoch = self._epoch

    def construct(self, instance: ContractInstance, args: list[Value], message: Message) -> None:
        instance.storage = _shadow_storage(instance.storage)
        instance.storage.epoch = self._epoch
        super().construct(instance, args, message)

    def enter(
        self,
        function: Function,
        args: Sequence[Value],
        instance: ContractInstance,
        message: Message,
        placeholder: Callable[[], None] | None = None,
    ) -> Frame:
        frame = super().enter(function, args, instance, message, placeholder)
        pending, self._pending = self._pending, None
        activation = next(self._next_activation)
        self._activations[frame] = activation
        self._active.add(activation)
        bound = pending is not None
        own: list[Labels] = [
            frozenset({Flow(param, activation, argument=bound)})
            for param in frame.function.parameters
        ]
        if pending is not None and len(pending) == len(own):
            own = [mine | theirs for mine, theirs in zip(own, pending, strict=True)]
        self._arguments[frame] = own
        return frame

    def results(self, frame: Frame) -> list[Value]:
        values = super().results(frame)
        returned = self._returned.pop(frame, None)
        if returned is None or len(returned) != len(values):
            shadow = self._frames.get(frame, {})
            returned = [flat(shadow.get(("latest", r), EMPTY)) for r in frame.function.returns]
        self._results = returned if len(returned) == len(values) else [EMPTY] * len(values)
        self._forget(frame)
        return values

    def bind_block_arguments(self, frame: Frame, pred: Node, node: Node) -> None:
        params = node.ssa_block_params
        args = pred.ssa_jump_args(node) if params else None
        labels = [self.labels(frame, arg) for arg in args or []]
        super().bind_block_arguments(frame, pred, node)
        for param, shadow in zip(params, labels, strict=False):
            self._set(frame, param, shadow)

    def finish(self) -> None:
        for (function, target), observed in self._observed.items():
            reported = {
                source
                for source in get_dependencies(target, function)
                if _is_source(source, function)
            }
            self.report.metrics["reported"] += len(reported)
            self.report.metrics["unobserved"] += len(reported - observed)

    # endregion
    # region Execution

    def execute(self, frame: Frame, ir: Operation) -> None:
        if not frame.ssa:
            super().execute(frame, ir)
            return
        operands = self._operand_labels(frame, ir)
        storage = frame.storage
        writing = storage.writing if isinstance(storage, ShadowStorage) else EMPTY
        stored = _yul_stored_value(ir)
        if isinstance(storage, ShadowStorage):
            written = self._written_labels(frame, ir, operands)
            storage.writing = written if stored is None else flat(self.labels(frame, stored))
        memory = self._memory_write(frame, ir)
        if isinstance(ir, INTERNAL_CALLS) and not _is_external_pointer(ir):
            self._pending = [flat(self.labels(frame, arg)) for arg in ir.arguments]
        try:
            super().execute(frame, ir)
        finally:
            self._pending = None
            if isinstance(storage, ShadowStorage):
                storage.writing = writing
        if memory is not None:
            self._memory_written(frame, ir, memory)
        if isinstance(ir, SolidityCall):
            operands = flat(operands) | self._builtin_labels(frame, ir)
        self._after(frame, ir, operands)

    def _operand_labels(self, frame: Frame, ir: Operation) -> Shadow:
        if isinstance(ir, (*UNION_OPERATIONS, Condition)):
            return EMPTY.union(*(flat(self.labels(frame, v)) for v in ir.read))
        if isinstance(ir, Unpack):
            shadow = self.labels(frame, ir.tuple)
            if isinstance(shadow, tuple) and ir.index < len(shadow):
                return shadow[ir.index]
            return flat(shadow)
        if isinstance(ir, Phi) and not isinstance(ir, BlockArgumentPhi):
            return self._phi_labels(frame, ir)
        if isinstance(ir, Return):
            return tuple(self._returned_labels(frame, ir))
        return EMPTY

    def _phi_labels(self, frame: Frame, ir: Phi) -> Labels:
        lvalue = ir.lvalue
        if not isinstance(lvalue, LocalIRVariable):
            return EMPTY
        if ir.node is frame.function.entry_point:
            return self._argument_labels(frame, lvalue.non_ssa_version)
        return flat(self.labels(frame, ir.rvalues[0])) if ir.rvalues else EMPTY

    def _returned_labels(self, frame: Frame, ir: Return) -> list[Labels]:
        labels: list[Labels] = []
        for var in ir.values:
            shadow = self.labels(frame, var)
            try:
                value = self.read(frame, var)
            except InterpreterError:
                return []
            if isinstance(value, tuple):
                labels += shadow if isinstance(shadow, tuple) else [shadow] * len(value)
            else:
                labels.append(flat(shadow))
        return labels

    def _written_labels(self, frame: Frame, ir: Operation, operands: Shadow) -> Labels:
        """The labels of the scalar `ir` writes in storage, if it writes one."""
        if not isinstance(ir, UNION_OPERATIONS):
            return EMPTY
        lvalue = ir.lvalue
        if isinstance(ir, Assignment):
            try:
                value = self.read(frame, ir.rvalue)
            except InterpreterError:
                return EMPTY
            if not _scalar(value):
                return EMPTY
        if isinstance(lvalue, (StateIRVariable, ReferenceVariable)):
            return flat(operands)
        return EMPTY

    def _after(self, frame: Frame, ir: Operation, operands: Shadow) -> None:
        if isinstance(ir, Return):
            if isinstance(operands, tuple):
                self._returned[frame] = list(operands)
            return
        if isinstance(ir, Condition):
            self._control[frame] = self._control.get(frame, EMPTY) | flat(operands)
            return
        if not isinstance(ir, OperationWithLValue) or ir.lvalue is None:
            return
        if isinstance(ir, (PhiCallback, BlockArgumentPhi, Index, Member, Length)):
            return
        if isinstance(ir.lvalue, StateIRVariable) and isinstance(ir, Phi):
            return
        shadow = self._defined_labels(frame, ir, operands)
        lvalue = ir.lvalue
        if isinstance(lvalue, ReferenceVariable):
            self._store_through(frame, ir, lvalue, flat(shadow))
            return
        self._set(frame, lvalue, shadow)
        if not isinstance(lvalue, StateIRVariable):
            self._check(frame, ir, lvalue, flat(shadow))

    def _defined_labels(self, frame: Frame, ir: OperationWithLValue, operands: Shadow) -> Shadow:
        lvalue = ir.lvalue
        if isinstance(ir, INTERNAL_CALLS) and not _is_external_pointer(ir):
            results = self._results
            if isinstance(lvalue, TupleVariable):
                return tuple(results)
            return results[0] if results else EMPTY
        if isinstance(ir, (*EXTERNAL_CALLS, InternalDynamicCall)) and lvalue is not None:
            result = convert_variable_to_non_ssa(lvalue)
            return frozenset({Flow(result, self._activations.get(frame, -1))})
        if isinstance(lvalue, StateIRVariable):
            labels = flat(operands)
            self._check_state(frame, ir, lvalue.non_ssa_version, labels)
            return labels
        return operands

    def _store_through(
        self, frame: Frame, ir: Operation, ref: ReferenceVariable, labels: Labels
    ) -> None:
        location = frame.locations.get(ref)
        if isinstance(location, MemoryLocation):
            try:
                scalar = _scalar(location.load())
            except InterpreterError:
                scalar = False
            container = location.container
            _, elements = self._memory.setdefault(id(container), (container, {}))
            elements[location.key] = labels if scalar else EMPTY
        elif isinstance(location, StorageLocation):
            root = _root_state(ref)
            if root is not None:
                self._check_state(frame, ir, root, labels)

    # endregion
    # region Inline assembly

    def _builtin_labels(self, frame: Frame, ir: SolidityCall) -> Labels:
        """What a builtin reads besides its operands: storage and memory words, the
        environment (`caller()` is msg.sender)."""
        name = ir.function.name
        environment = YUL_ENVIRONMENT.get(name)
        if environment is not None:
            activation = self._activations.get(frame, -1)
            return frozenset({Flow(environment, activation)})
        if name in ("sload(uint256)", "tload(uint256)") and isinstance(
            frame.storage, ShadowStorage
        ):
            slot = self._word(frame, ir.arguments[0])
            transient = name.startswith("t")
            return EMPTY if slot is None else frame.storage.word_labels(slot, transient)
        if name == "mload(uint256)":
            address = self._word(frame, ir.arguments[0])
            return EMPTY if address is None else self._memory_labels(address)
        return EMPTY

    def _word(self, frame: Frame, var: object) -> int | None:
        try:
            return read_word(self, frame, var)
        except InterpreterError:
            return None

    def _memory_labels(self, address: int) -> Labels:
        memory = memory_of(self)
        entry = self._words.get((id(memory), address))
        if entry is None or memory.read(address, 32) != entry[1]:
            return EMPTY
        return entry[0]

    def _memory_write(self, frame: Frame, ir: Operation) -> tuple[int, Labels] | None:
        """Before a builtin writing memory: the address and labels of the word `mstore`
        writes (address -1 for other writes)."""
        if not isinstance(ir, SolidityCall) or ir.function.name not in MEMORY_WRITES:
            return None
        if ir.function.name != "mstore(uint256,uint256)":
            return -1, EMPTY
        address = self._word(frame, ir.arguments[0])
        labels = flat(self.labels(frame, ir.arguments[1]))
        return (-1 if address is None else address), labels

    def _memory_written(self, frame: Frame, ir: Operation, write: tuple[int, Labels]) -> None:
        """Raw writes may change any memory object: the labels of their elements are dropped,
        and an `mstore` records its word's."""
        self._memory.clear()
        address, labels = write
        memory = memory_of(self)
        if address >= 0 and labels:
            self._words[(id(memory), address)] = (labels, memory.read(address, 32), memory)

    # endregion
    # region Labels

    def labels(self, frame: Frame, var: object) -> Shadow:
        if isinstance(var, Constant) or var is None:
            return EMPTY
        if isinstance(var, list):
            return EMPTY.union(*(flat(self.labels(frame, item)) for item in var))
        activation = self._activations.get(frame, -1)
        if isinstance(var, SolidityVariable):
            return frozenset({Flow(var, activation)})
        if isinstance(var, StateIRVariable):
            state = Flow(var.non_ssa_version, activation)
            return frozenset({state}) | self._state_labels(frame, var)
        if isinstance(var, StateVariable):
            return frozenset({Flow(var, activation)})
        if isinstance(var, ReferenceVariable):
            return self._reference_labels(frame, var)
        shadow = self._frames.get(frame, {})
        if isinstance(var, LocalIRVariable):
            known = shadow.get(version_key(var))
            if known is None and var.index == 0:
                return self._argument_labels(frame, var.non_ssa_version)
            return EMPTY if known is None else known
        return shadow.get(var, EMPTY)

    def _argument_labels(self, frame: Frame, param: object) -> Labels:
        parameters = frame.function.parameters
        arguments = self._arguments.get(frame, [])
        for index, candidate in enumerate(parameters):
            if candidate is param and index < len(arguments):
                return arguments[index]
        return EMPTY

    def _state_labels(self, frame: Frame, var: StateIRVariable) -> Labels:
        storage = frame.storage
        state = var.non_ssa_version
        if not isinstance(storage, ShadowStorage) or state.is_constant or state.is_immutable:
            return EMPTY
        try:
            return storage.labels_of(self.state_ref(frame.instance, state))
        except InterpreterError:
            return EMPTY

    def _reference_labels(self, frame: Frame, ref: ReferenceVariable) -> Labels:
        location = frame.locations.get(ref)
        if isinstance(location, StorageLocation):
            storage = location.storage
            root = _root_state(ref)
            activation = self._activations.get(frame, -1)
            labels = frozenset({Flow(root, activation)}) if root is not None else EMPTY
            if isinstance(storage, ShadowStorage):
                labels |= storage.labels_of(location.ref)
            return labels
        if isinstance(location, MemoryLocation):
            _, elements = self._memory.get(id(location.container), (None, {}))
            return elements.get(location.key, EMPTY)
        return EMPTY

    def _set(self, frame: Frame, var: object, shadow: Shadow) -> None:
        values = self._frames.setdefault(frame, {})
        if isinstance(var, LocalIRVariable):
            values[version_key(var)] = shadow
            values[("latest", var.non_ssa_version)] = shadow
        elif not isinstance(var, StateIRVariable):
            values[var] = shadow

    def _forget(self, frame: Frame) -> None:
        self._active.discard(self._activations.get(frame, -1))
        tables = (self._frames, self._arguments, self._control, self._returned, self._activations)
        for table in tables:
            table.pop(frame, None)

    # endregion
    # region Checks

    def _own(self, frame: Frame, flow: Flow) -> bool:
        """A flow within the run of the frame's function: its source was read by the frame or
        by a call it made (activations are numbered in call order), not by a caller."""
        activation = self._activations.get(frame)
        return not flow.stored and activation is not None and flow.activation >= activation

    def _contexts(self, frame: Frame, flow: Flow, function: Function) -> list[Function | Contract]:
        contexts: list[Function | Contract] = []
        if flow.argument and flow.activation not in self._active:
            # The parameter of a call that returned: its value is the caller's argument,
            # whose own flows the value carries too
            return contexts
        if self._own(frame, flow) and _owner(flow.source) in (None, function):
            contexts.append(function)
        contract = _contract_of(function)
        if contract is not None:
            contexts.append(contract)
        return contexts

    def _check(self, frame: Frame, ir: Operation, lvalue: Variable, labels: Labels) -> None:
        function = ir.node.function
        target = convert_variable_to_non_ssa(lvalue)
        if not isinstance(target, Variable) or getattr(lvalue, "is_storage", False):
            # A storage pointer holds a location, not a value
            return
        try:
            if isinstance(self.read(frame, lvalue), StorageRef):
                return
        except InterpreterError:
            return
        observed = self._observed.setdefault((function, target), set())
        for flow in labels:
            contexts = self._contexts(frame, flow, function)
            if function in contexts:
                observed.add(flow.source)
            for context in contexts:
                self._check_flow(function, lvalue, target, flow.source, context)
        self._count_implicit(frame, function, target, labels)

    def _check_state(
        self, frame: Frame, ir: Operation, state: StateVariable, labels: Labels
    ) -> None:
        """A write of `labels` into the state variable `state` (directly or through a ref)."""
        function = ir.node.function
        for flow in labels:
            if flow.source is state:
                continue
            for context in self._contexts(frame, flow, function):
                self._check_flow(function, None, state, flow.source, context)

    def _check_flow(
        self,
        function: Function,
        ssa: Variable | None,
        target: Variable,
        label: Source,
        context: Function | Contract,
    ) -> None:
        kind = "function" if isinstance(context, Function) else "contract"
        checks = [("is_dependent", lambda: is_dependent(target, label, context))]
        if ssa is not None:
            checks.append(("ssa dependencies", lambda: _ssa_depends(ssa, label, context)))
        if label in self.inputs:
            checks.append(("is_tainted", lambda: is_tainted(target, context)))
            if ssa is not None:
                checks.append(("is_tainted_ssa", lambda: is_tainted_ssa(ssa, context)))
        for name, check in checks:
            key = (name, ssa or target, label, context)
            if key not in self._verdicts:
                self.report.checked += 1
                self._verdicts[key] = check()
                if not self._verdicts[key]:
                    detail = f"carries {_describe(label)} but {name} is false ({kind} context)"
                    shown = getattr(ssa, "ssa_name", None) or str(target)
                    self.report.add(Violation(function.canonical_name, shown, detail))

    def _count_implicit(
        self, frame: Frame, function: Function, target: Variable, labels: Labels
    ) -> None:
        explicit = {flow.source for flow in labels}
        implicit = {
            flow.source
            for flow in self._control.get(frame, EMPTY)
            if flow.source not in explicit and function in self._contexts(frame, flow, function)
        }
        self.report.metrics["implicit"] += len(implicit)
        for source in implicit:
            key = ("implicit", target, source, function)
            if key not in self._verdicts:
                self._verdicts[key] = is_dependent(target, source, function)
            self.report.metrics["implicit-reported"] += self._verdicts[key]

    # endregion


def _yul_stored_value(ir: Operation) -> object | None:
    """The value an `sstore` or `tstore` writes."""
    if isinstance(ir, SolidityCall) and ir.function.name in (
        "sstore(uint256,uint256)",
        "tstore(uint256,uint256)",
    ):
        return ir.arguments[1]
    return None


def _is_external_pointer(ir: Operation) -> bool:
    return isinstance(ir, InternalDynamicCall) and ir.function_type.is_external


def _root_state(ref: ReferenceVariable) -> StateVariable | None:
    """The state variable a chain of references starts from, if any."""
    current: object = ref
    seen: set[int] = set()
    while isinstance(current, ReferenceVariable) and id(current) not in seen:
        seen.add(id(current))
        current = current.points_to
    if isinstance(current, StateIRVariable):
        return current.non_ssa_version
    return current if isinstance(current, StateVariable) else None


def _ssa_depends(ssa: Variable, label: Source, context: Function | Contract) -> bool:
    if convert_variable_to_non_ssa(ssa) == label:
        return True
    return any(
        convert_variable_to_non_ssa(dep) == label for dep in get_dependencies_ssa(ssa, context)
    )


def _is_source(source: object, function: Function) -> bool:
    if isinstance(source, (SolidityVariable, StateVariable)):
        return True
    return isinstance(source, LocalVariable) and source in function.parameters


def _describe(label: Source) -> str:
    owner = _owner(label)
    return f"{label} of {owner.canonical_name}" if owner is not None else str(label)
