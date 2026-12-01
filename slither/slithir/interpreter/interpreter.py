"""Execute SlithIR (non-SSA) of Solidity contracts against an explicit EVM-like state."""

import sys
import threading
from collections.abc import Callable, Sequence
from typing import TypeVar
from decimal import Decimal

from eth_utils.crypto import keccak

from slither.core.declarations.visibility import Visibility
from slither.core.cfg.node import Node, NodeType
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations.contract import Contract
from slither.core.declarations.dispatch import bound_in
from slither.core.declarations.function import Function
from slither.core.declarations.function_contract import FunctionContract
from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.solidity_types.mapping_type import MappingType
from slither.core.solidity_types.type import Type
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.top_level_variable import TopLevelVariable
from slither.core.variables.variable import Variable
from slither.slithir.interpreter.abi import (
    abi_decode,
    abi_encode,
    calldata_offsets,
    selector_of,
)
from slither.slithir.interpreter.calldata import decode_arguments, in_calldata
from slither.slithir.interpreter.conversions import coerce
from slither.slithir.interpreter.errors import (
    InterpreterError,
    SelfDestructed,
    Panic,
    Revert,
    StackOverflow,
    StepLimitExceeded,
    Unsupported,
    YulReturn,
    panic_data,
)
from slither.slithir.interpreter.frame import Frame, StorageLocation, to_memory_value
from slither.slithir.interpreter.machine import (
    BlockEnv,
    CallContext,
    ContractInstance,
    Message,
    TxResult,
    World,
    create2_address,
    create_address,
)
from slither.slithir.interpreter.precompiles import is_precompile, run_precompile
from slither.slithir.interpreter.storage import Storage
from slither.utils.type import library_signature
from slither.slithir.interpreter.vyper.entry import (
    VyperEntry,
    dispatch as vyper_dispatch,
    entry_points as vyper_entry_points,
    has_lock,
    reentrancy_lock,
    validate_argument,
)
from slither.slithir.interpreter.vyper.storage import VyperStorage
from slither.slithir.interpreter.types import (
    value_type,
    bytes_n,
    DECIMAL_SCALE,
    int_info,
    is_decimal,
    is_value_type,
    name_of,
    struct_members,
    struct_of,
    type_of,
    unalias,
)
from slither.slithir.interpreter.values import (
    BytesValue,
    StorageRef,
    Value,
    copy_memory,
    default_value,
)
from slither.slithir.operations.operation import Operation
from slither.slithir.variables.constant import Constant
from slither.slithir.variables.local_variable import LocalIRVariable
from slither.slithir.variables.reference import ReferenceVariable
from slither.slithir.variables.state_variable import StateIRVariable
from slither.slithir.variables.temporary import TemporaryVariable

ENTRY = Function | StateVariable
UINT256 = ElementaryType("uint256")
MAX_CODE_SIZE = 24576
# The EVM stack holds 1024 words and a message call nests at most 1024 deep: a deeper chain of
# calls, internal or external, halts the call that makes it
MAX_CALL_DEPTH = 1024
# The Python frames and C stack the interpreter needs for MAX_CALL_DEPTH nested calls
_PYTHON_FRAMES_PER_CALL = 64
_STACK_BYTES = 1 << 30
VYPER_SEMANTICS = (0, 8, 0)


# The EVM stack holds 1024 words per message call. Solidity code does not say how many words a
# frame takes: an activation of a function already running takes at least its return address
# and arguments (neither code generator inlines a recursive function), and a frame at most its
# return address, its local variables and STACK_SLACK words of temporaries; the dispatcher takes
# at most STACK_BASE words
STACK_LIMIT = 1024
STACK_BASE = 8
STACK_SLACK = 4

_T = TypeVar("_T")


def with_call_stack[T](run: Callable[[], T]) -> T:
    """
    run() in a thread whose Python recursion limit and C stack hold MAX_CALL_DEPTH nested calls:
    the interpreter recurses on calls, and must reach the EVM limit before Python's.
    """
    if threading.current_thread().name == _STACK_THREAD:
        return run()
    outcome: list[T] = []
    failure: list[BaseException] = []

    def target() -> None:
        try:
            outcome.append(run())
        except BaseException as error:  # re-raised in the calling thread
            failure.append(error)

    previous_stack = threading.stack_size(_STACK_BYTES)
    previous_limit = sys.getrecursionlimit()
    sys.setrecursionlimit(max(previous_limit, MAX_CALL_DEPTH * _PYTHON_FRAMES_PER_CALL))
    try:
        thread = threading.Thread(target=target, name=_STACK_THREAD)
        thread.start()
        thread.join()
    finally:
        threading.stack_size(previous_stack)
        sys.setrecursionlimit(previous_limit)
    if failure:
        raise failure[0]
    return outcome[0]


_STACK_THREAD = "slithir-interpreter"


def _called_library_directly(world: World, instance: ContractInstance, entry: Function) -> bool:
    """solc's call protection: a library function that may change the state reverts unless it
    runs in a DELEGATECALL (on the storage of another account)."""
    if not instance.contract.is_library or entry.view or entry.pure:
        return False
    own = world.instances.get(instance.address)
    return own is not None and own.contract is instance.contract


class Interpreter:
    """A SlithIR interpreter for one compilation unit.

    Contracts are deployed and called with ABI-encoded data, exactly like transactions, so
    results can be compared byte for byte with an EVM running the compiled bytecode.
    """

    def __init__(
        self,
        compilation_unit: SlitherCompilationUnit,
        block: BlockEnv | None = None,
        max_steps: int = 1_000_000,
        ssa: bool = False,
    ) -> None:
        """With `ssa`, functions run their SSA form (node.irs_ssa and block arguments)."""
        self.compilation_unit = compilation_unit
        self.ssa = ssa
        self.block = block or BlockEnv()
        self.world = World()
        self.vyper = compilation_unit.is_vyper
        # Constructors and modifiers follow solc's pipeline (see construct and restart_body)
        self.legacy = compilation_unit.legacy_codegen
        # Vyper checks arithmetic and shifts like Solidity >= 0.8 (but reverts without data)
        self.version = VYPER_SEMANTICS if self.vyper else compilation_unit.solc_version_tuple
        self.max_steps = max_steps
        self.steps = 0
        # Calls running, internal and external
        self.depth = 0
        # The value of each constant, read in checked or in unchecked arithmetic
        self.constants: dict[tuple[Variable, bool], Value] = {}
        self._top_level_initializers: dict[Variable, tuple[Node, Variable]] = {}
        self._entry_points: dict[Contract, dict[bytes, ENTRY]] = {}
        self._coder_v1: dict[Contract, bool] = {}
        self._vyper_entry_points: dict[Contract, dict[bytes, VyperEntry]] = {}
        # The message calls running (their memory and return data)
        self.contexts: list[CallContext] = []
        self._init_codes: list[tuple[bytes, Contract]] | None = None

    @property
    def context(self) -> CallContext:
        if not self.contexts:
            raise InterpreterError("no message call is running")
        return self.contexts[-1]

    # Transactions ------------------------------------------------------------------------

    def deploy(
        self,
        contract: Contract,
        sender: int,
        address: int | None = None,
        args_data: bytes = b"",
        value: int = 0,
    ) -> tuple[TxResult, int]:
        """Create `contract` (constructor arguments ABI-encoded in `args_data`)."""
        return with_call_stack(lambda: self._deploy(contract, sender, address, args_data, value))

    def _deploy(
        self,
        contract: Contract,
        sender: int,
        address: int | None = None,
        args_data: bytes = b"",
        value: int = 0,
    ) -> tuple[TxResult, int]:
        self.steps = 0
        if address is None:
            nonce = self.world.nonces.get(sender, 0)
            address = create_address(sender, nonce)
        self.world.nonces[sender] = self.world.nonces.get(sender, 0) + 1
        log_start = len(self.world.logs)
        # A contract without a constructor of its own is deployed without arguments
        own = contract.constructors_declared
        params = own.parameters if own is not None else []
        types = [type_of(p) for p in params]
        try:
            args = abi_decode(args_data, types, self.coder_v1(contract))
            if self.vyper:
                for arg, t in zip(args, types, strict=True):
                    validate_argument(arg, t)
        except Revert:
            return TxResult(False, b"", ()), address
        # The constructor arguments are a part of the creation code: msg.data is empty
        message = Message(sender, value, b"", sender)
        success, output = self.create(contract, args, message, address)
        self.world.end_transaction()
        return TxResult(success, output, tuple(self.world.logs[log_start:])), address

    def transact(self, sender: int, to: int, data: bytes, value: int = 0) -> TxResult:
        return with_call_stack(lambda: self._transact(sender, to, data, value))

    def _transact(self, sender: int, to: int, data: bytes, value: int) -> TxResult:
        self.steps = 0
        self.world.nonces[sender] = self.world.nonces.get(sender, 0) + 1
        log_start = len(self.world.logs)
        try:
            success, output = self.message_call(Message(sender, value, data, sender), to)
        except RecursionError as error:
            # Only gas bounds the depth of calls in the EVM, which the interpreter does not model
            raise Unsupported("calls nested deeper than the interpreter can run") from error
        self.world.end_transaction()
        return TxResult(success, output, tuple(self.world.logs[log_start:]))

    def storage_of(self, address: int) -> Storage:
        return self.world.instances[address].storage

    # Message calls -----------------------------------------------------------------------

    def revert_data(self, error: Revert | Panic) -> bytes:
        if isinstance(error, Revert):
            return error.data
        if self.vyper:
            return b""
        return panic_data(error.code) if self.version >= (0, 8, 0) else b""

    def message_call(self, message: Message, to: int, static: bool = False) -> tuple[bool, bytes]:
        """A call (a STATICCALL with `static`, which fails when it changes the state: the
        interpreter checks the state after the call, so a change that the callee makes in a
        call whose failure it catches fails the whole static call)."""
        before = self.world.snapshot() if static else None
        success, output = self._message_call(message, to)
        if before is not None and success and self.world.changed_since(before):
            self.world.restore(before)
            success, output = False, b""
        self.returned(output)
        return success, output

    def returned(self, output: bytes) -> None:
        """A call or creation of the running message call returned `output`."""
        if self.contexts:
            self.contexts[-1].returndata = output

    def _message_call(self, message: Message, to: int) -> tuple[bool, bytes]:
        snapshot = self.world.snapshot()
        if not self.world.transfer(message.sender, to, message.value):
            return False, b""
        instance = self.world.code_at(to)
        if instance is None:
            return True, run_precompile(to, message.data) if is_precompile(to) else b""
        try:
            return True, self.dispatch(instance, message)
        except SelfDestructed:
            return True, b""
        except (Revert, Panic) as error:
            self.world.restore(snapshot)
            return False, self.revert_data(error)

    def delegate_call(
        self, instance: ContractInstance, message: Message, to: int
    ) -> tuple[bool, bytes]:
        """Run the code at `to` on the storage of `instance`, keeping the message."""
        success, output = self._delegate_call(instance, message, to)
        self.returned(output)
        return success, output

    def _delegate_call(
        self, instance: ContractInstance, message: Message, to: int
    ) -> tuple[bool, bytes]:
        code = self.world.code_at(to)
        if code is None:
            return True, run_precompile(to, message.data) if is_precompile(to) else b""
        view = ContractInstance(code.contract, instance.address, instance.storage, code.immutables)
        snapshot = self.world.snapshot()
        try:
            return True, self.dispatch(view, message)
        except SelfDestructed:
            return True, b""
        except (Revert, Panic) as error:
            self.world.restore(snapshot)
            return False, self.revert_data(error)

    def coder_v1(self, contract: Contract) -> bool:
        """Whether the code of `contract` decodes ABI data with solc's ABI coder v1: its file
        selects it (`pragma abicoder v1`), or selects no coder and solc is older than 0.8.0."""
        cached = self._coder_v1.get(contract)
        if cached is not None:
            return cached
        coders = {pragma.abi_coder for pragma in contract.file_scope.pragmas} - {None}
        if self.vyper:
            v1 = False
        elif coders:
            v1 = coders == {1}
        else:
            v1 = self.version < (0, 8, 0)
        self._coder_v1[contract] = v1
        return v1

    def runtime_code_size(self, contract: Contract) -> int:
        return len(_runtime_bytecode(contract) or "") // 2

    def runtime_code(self, address: int) -> bytes:
        """Deployed code of an account (empty for accounts without code)."""
        instance = self.world.code_at(address)
        if instance is None:
            return b""
        if instance.code is not None:
            return instance.code
        return self.contract_code(instance.contract)

    def contract_code(self, contract: Contract) -> bytes:
        """The deployed code of `contract` (the code of its immutables is not modelled)."""
        if any(v.is_immutable for v in contract.state_variables):
            raise Unsupported(f"code of {contract.name}, which has immutables")
        code = _runtime_bytecode(contract)
        if code is None:
            raise Unsupported(f"no runtime bytecode for {contract.name}")
        return bytes.fromhex(code)

    def code_hash(self, address: int) -> bytes:
        """keccak of the code; keccak("") for existing accounts without code, 0 for empty ones."""
        code = self.runtime_code(address)
        exists = self.world.balances.get(address, 0) > 0 or self.world.nonces.get(address, 0) > 0
        if not code and not exists:
            return bytes(32)
        return keccak(code)

    def init_code(self, contract: Contract) -> bytes:
        """The creation code of `contract`, as the compiler gave it."""
        code = _init_bytecode(contract)
        if code is None or "__" in code:
            raise Unsupported(f"no creation code for {contract.name} (unlinked libraries?)")
        return bytes.fromhex(code)

    def contract_of_init_code(self, init_code: bytes) -> tuple[Contract, bytes]:
        """The contract whose creation code starts `init_code`, and the constructor arguments
        that follow it."""
        if self._init_codes is None:
            codes: list[tuple[bytes, Contract]] = []
            for contract in self.compilation_unit.contracts:
                code = _init_bytecode(contract)
                if code is not None and code and "__" not in code:
                    codes.append((bytes.fromhex(code), contract))
            self._init_codes = sorted(codes, key=lambda item: -len(item[0]))
        for code, contract in self._init_codes:
            if init_code.startswith(code):
                return contract, init_code[len(code) :]
        raise Unsupported("creation from code that is not the creation code of a contract")

    def create_from_code(
        self, frame: Frame, value: int, init_code: bytes, salt: bytes | None
    ) -> int:
        """`create` or `create2` in assembly: the address created, 0 on failure."""
        contract, args_data = self.contract_of_init_code(init_code)
        creator = frame.instance.address
        address = self.new_address(creator, salt, init_code)
        own = contract.constructors_declared
        types = [type_of(p) for p in own.parameters] if own is not None else []
        try:
            args = abi_decode(args_data, types, self.coder_v1(contract))
        except Revert:
            self.returned(b"")
            return 0
        message = Message(creator, value, b"", frame.message.origin)
        success, _ = self.create(contract, args, message, address)
        return address if success else 0

    def new_address(self, creator: int, salt: bytes | None, init_code: bytes) -> int:
        """The address of a contract `creator` creates (CREATE2 with a salt), which moves the
        nonce of the creator."""
        nonce = self.world.nonces.get(creator, 1)
        self.world.nonces[creator] = nonce + 1
        if salt is None:
            return create_address(creator, nonce)
        return create2_address(creator, salt, init_code)

    def create(
        self, contract: Contract, args: list[Value], message: Message, address: int
    ) -> tuple[bool, bytes]:
        success, output = self._create(contract, args, message, address)
        self.returned(output)
        return success, output

    def _create(
        self, contract: Contract, args: list[Value], message: Message, address: int
    ) -> tuple[bool, bytes]:
        if self.world.code_at(address) is not None or self.world.nonces.get(address, 0):
            # An address collision fails the creation
            return False, b""
        snapshot = self.world.snapshot()
        storage = (
            VyperStorage()
            if self.vyper
            else Storage(
                whole_struct_slots=not self.legacy, overlap_guard=self.version >= (0, 8, 39)
            )
        )
        instance = ContractInstance(contract, address, storage, deployed=False)
        self.world.instances[address] = instance
        self.world.nonces[address] = 1
        self.world.created.add(address)
        try:
            if not self.world.transfer(message.sender, address, message.value):
                raise Revert(b"", "insufficient balance")
            self.contexts.append(CallContext())
            try:
                self.construct(instance, args, message)
            finally:
                self.contexts.pop()
            if self.runtime_code_size(contract) > MAX_CODE_SIZE:
                raise Revert(b"", "code size limit (EIP-170)")
            instance.deployed = True
            return True, b""
        except SelfDestructed:
            return True, b""
        except (Revert, Panic) as error:
            self.world.restore(snapshot)
            return False, self.revert_data(error)

    def entry_points(self, contract: Contract) -> dict[bytes, ENTRY]:
        cached = self._entry_points.get(contract)
        if cached is not None:
            return cached
        entries: dict[bytes, ENTRY] = {}
        for function in contract.functions:
            if _is_entry_point(function) and function.is_implemented:
                if contract.is_library:
                    signature = library_signature(function.name, function.parameters)
                    entries[keccak(text=signature)[:4]] = function
                    continue
                types = [type_of(p) for p in function.parameters]
                entries[selector_of(function.name, types)] = function
        for var in contract.state_variables:
            if var.visibility == "public":
                # A public variable implements an interface function, or overrides a function
                # of a base contract (a variable cannot be overridden)
                params, _ = getter_types(var)
                entries[selector_of(name_of(var), params)] = var
        self._entry_points[contract] = entries
        return entries

    def vyper_entry_points(self, contract: Contract) -> dict[bytes, VyperEntry]:
        cached = self._vyper_entry_points.get(contract)
        if cached is None:
            cached = vyper_entry_points(contract)
            self._vyper_entry_points[contract] = cached
        return cached

    def dispatch(self, instance: ContractInstance, message: Message) -> bytes:
        """Run the code of `instance` on `message`, in a message call of its own."""
        self.contexts.append(CallContext())
        try:
            return self._dispatch(instance, message)
        except YulReturn as returned:
            return returned.data
        finally:
            self.contexts.pop()

    def _dispatch(self, instance: ContractInstance, message: Message) -> bytes:
        if self.vyper:
            return vyper_dispatch(self, instance, message)
        entry = self.entry_points(instance.contract).get(message.data[:4])
        if len(message.data) < 4 or entry is None:
            return self.fallback(instance, message)
        if message.value and not (isinstance(entry, Function) and entry.payable):
            # getters are view functions, which are not payable
            raise Revert(b"", "non-payable function received value")
        if isinstance(entry, StateVariable):
            return self.run_getter(instance, entry, message)
        if _called_library_directly(self.world, instance, entry):
            raise Revert(b"", "call to a library function that changes the state")
        types = [type_of(p) for p in entry.parameters]
        args = self._entry_arguments(instance, entry, types, message.data)
        calldata = calldata_offsets(entry.parameters, types, message.data)
        results = self.call(entry, args, instance, message, calldata=calldata)
        results = [self.materialize(instance.storage, value) for value in results]
        return abi_encode(results, [type_of(r) for r in entry.returns])

    def fallback(self, instance: ContractInstance, message: Message) -> bytes:
        contract = instance.contract
        receive = next((f for f in contract.functions if f.is_receive), None)
        fallback = next((f for f in contract.functions if f.is_fallback), None)
        target = receive if not message.data and receive is not None else fallback
        if target is None:
            raise Revert(b"", "no function matches the selector")
        if message.value and not target.payable:
            raise Revert(b"", "non-payable fallback received value")
        if target.parameters:
            raise Unsupported("fallback with parameters")
        self.call(target, [], instance, message)
        return b""

    def run_getter(self, instance: ContractInstance, var: StateVariable, message: Message) -> bytes:
        params, returns = getter_types(var)
        if var.is_constant:
            # The getter is checked code
            return abi_encode([self.constant_of(instance, message, var, True)], returns)
        if var.is_immutable:
            value = instance.immutables.get(var, default_value(type_of(var)))
            return abi_encode([value], returns)
        v1 = self.coder_v1(instance.contract)
        args = abi_decode(message.data[4:], params, v1, check_enums=False)
        storage = instance.storage
        ref = self.state_ref(instance, var)
        for arg in args:
            if isinstance(unalias(ref.type), MappingType):
                ref = storage.mapping_entry(ref, arg)
            elif isinstance(arg, int) and not isinstance(arg, bool) and arg < storage.length(ref):
                ref = storage.element(ref, arg)
            else:
                raise Revert(b"", "getter index out of bounds")
        struct = struct_of(unalias(ref.type))
        if struct is None:
            values = [storage.to_memory(ref)]
        else:
            members = _getter_members(var)
            values = [storage.to_memory(storage.member(ref, name)) for name, _ in members]
        return abi_encode(values, returns)

    # Functions ---------------------------------------------------------------------------

    def resolve(self, function: Function, contract: Contract) -> Function:
        """The copy of `function` that belongs to `contract` (virtual dispatch happens in IR)."""
        if not isinstance(function, FunctionContract):
            return function
        return bound_in(contract, function)

    def call(
        self,
        function: Function,
        args: Sequence[Value],
        instance: ContractInstance,
        message: Message,
        placeholder: Callable[[], None] | None = None,
        *,
        calldata: dict[object, int] | None = None,
    ) -> list[Value]:
        """`calldata` gives the calldata offsets of the parameters of the function a message
        calls (that assembly reads)."""
        if self.depth >= MAX_CALL_DEPTH:
            raise Revert(b"", f"more than {MAX_CALL_DEPTH} nested calls")
        frame = self.enter(function, args, instance, message, placeholder)
        if calldata is not None:
            frame.calldata = calldata
        function = frame.function
        words = self.stack_frame(function, placeholder is not None)
        self.depth += 1
        try:
            if self.vyper and has_lock(function):
                with reentrancy_lock(self.world, instance.address, function):
                    self.run(frame, function.entry_point)
            else:
                self.run(frame, function.entry_point)
        except StackOverflow:
            raise
        except Exception as error:
            if words[2]:
                raise _stack_unknown(function) from error
            raise
        finally:
            self.depth -= 1
            self.leave_stack_frame(function, words)
        if words[2]:
            raise _stack_unknown(function)
        return self.results(frame)

    def _entry_arguments(
        self, instance: ContractInstance, entry: Function, types: list[Type], data: bytes
    ) -> list[Value]:
        """The arguments of an external call of `entry`; a library function takes a storage
        pointer as its slot."""
        storage = [p.is_storage for p in entry.parameters]
        abi_types = [
            ElementaryType("uint256") if s else t for s, t in zip(storage, types, strict=True)
        ]
        if self.coder_v1(instance.contract):
            args = abi_decode(data[4:], abi_types, True)
        else:
            locations = [p.location for p in entry.parameters]
            args = decode_arguments(data[4:], locations, abi_types)
        return [
            StorageRef(t, a) if s and isinstance(a, int) else a
            for s, t, a in zip(storage, types, args, strict=True)
        ]

    def stack_frame(self, function: Function, modifier: bool) -> tuple[int, int, bool]:
        """Account for the stack words of a call of `function`: low and high bounds, and
        whether this call is the first that may overflow the stack.

        From that call on, the calls run until they surely overflow the stack (and fail, like
        in the EVM), or end: the interpreter cannot tell whether the EVM ran them, and reports
        that it does not model them.
        """
        if self.vyper or not self.contexts:
            # Vyper keeps its frames in memory, and has no recursion
            return 0, 0, False
        context = self.contexts[-1]
        high = 1 + len(function.local_variables) + STACK_SLACK
        low = 0
        if not modifier and context.active.get(function, 0) > 0:
            low = 1 + len(function.parameters)
        if context.stack_low + low > STACK_LIMIT:
            raise StackOverflow()
        within = STACK_BASE + context.stack_high <= STACK_LIMIT
        context.stack_low += low
        context.stack_high += high
        context.active[function] = context.active.get(function, 0) + 1
        crosses = within and STACK_BASE + context.stack_high > STACK_LIMIT
        return low, high, crosses

    def leave_stack_frame(self, function: Function, words: tuple[int, int, bool]) -> None:
        if self.vyper or not self.contexts:
            return
        context = self.contexts[-1]
        context.stack_low -= words[0]
        context.stack_high -= words[1]
        context.active[function] -= 1

    def enter(
        self,
        function: Function,
        args: Sequence[Value],
        instance: ContractInstance,
        message: Message,
        placeholder: Callable[[], None] | None = None,
    ) -> Frame:
        """The frame of a call of `function`, with its arguments, before it runs."""
        function = self.resolve(function, instance.contract)
        if not function.is_implemented:
            raise InterpreterError(f"call to unimplemented function {function.canonical_name}")
        frame = Frame(function, instance, message, placeholder, self.ssa)
        if len(args) != len(function.parameters):
            raise InterpreterError(f"{function.canonical_name} called with {len(args)} arguments")
        for param, arg in zip(function.parameters, args, strict=True):
            self.write_local(frame, param, arg)
            frame.arguments[param] = frame.variables[param]
        for ret in function.returns:
            frame.variables[ret] = self.initial_local(ret)
        return frame

    def body_entry(self, frame: Frame) -> dict[object, Value]:
        """The parameters and return variables when a modifier is entered, its arguments
        evaluated (they may assign both): via-IR starts each run of `_` from them."""
        function = frame.function
        return {
            var: frame.variables[var]
            for var in [*function.parameters, *function.returns]
            if var in frame.variables
        }

    def restart_body(self, frame: Frame, entry: dict[object, Value]) -> None:
        """Before each run of the rest of a function from a modifier's placeholder `_`.

        via-IR implements each modifier as a function that passes the parameters and return
        variables it was entered with (`entry`) to every run of `_`, and returns the values of
        the last run. The legacy code generator runs the body on one set of parameters and
        return variables: a run sees what the previous one left, and a `return` of a previous
        run only set the return variables.
        """
        returned, frame.returned = frame.returned, None
        if not self.legacy:
            frame.variables.update(entry)
            return
        if returned is not None and len(returned) == len(frame.function.returns):
            for ret, value in zip(frame.function.returns, returned, strict=True):
                frame.variables[ret] = self.local_value(frame, ret, value)
        if frame.ssa:
            from slither.slithir.interpreter.ssa import continue_with_latest

            continue_with_latest(frame)

    def results(self, frame: Frame) -> list[Value]:
        returns = frame.function.returns
        if frame.returned is None:
            return [frame.variables.get(r, self.initial_local(r)) for r in returns]
        values = frame.returned
        if not returns:
            # `return f();` where f returns nothing (or `return delete x;`)
            return []
        if len(values) != len(returns):
            raise InterpreterError(f"{frame.function.canonical_name} returned {len(values)} values")
        return [
            self.local_value(frame, ret, value) for ret, value in zip(returns, values, strict=True)
        ]

    def run(
        self,
        frame: Frame,
        node: Node | None,
        pred: Node | None = None,
        until: Node | None = None,
    ) -> Node | None:
        """Run from `node` (entered from `pred`, whose jump arguments SSA mode binds).

        The run stops before `until`; it returns the last node it ran.
        """
        from slither.slithir.interpreter.operations import step_node

        while node is not None and node is not until and not frame.stopped:
            if frame.ssa and pred is not None:
                self.bind_block_arguments(frame, pred, node)
            elif frame.ssa and node is frame.function.entry_point:
                self.bind_entry(frame, node)
            pred, node = node, step_node(self, frame, node)
        return pred

    def bind_entry(self, frame: Frame, node: Node) -> None:
        """SSA mode: define the parameters of the entry node (see interpreter.ssa)."""
        from slither.slithir.interpreter.ssa import bind_entry

        bind_entry(self, frame, node)

    def bind_block_arguments(self, frame: Frame, pred: Node, node: Node) -> None:
        """SSA mode: pass the jump arguments of the edge `pred -> node` (see interpreter.ssa)."""
        from slither.slithir.interpreter.ssa import bind_block_arguments

        bind_block_arguments(self, frame, pred, node)

    def execute(self, frame: Frame, ir: Operation) -> None:
        from slither.slithir.interpreter.operations import execute_operation

        self.steps += 1
        if self.steps > self.max_steps:
            raise StepLimitExceeded(f"more than {self.max_steps} operations")
        frame.operation = ir
        if frame.ssa:
            from slither.slithir.interpreter.ssa import before_operation

            before_operation(self, frame, ir)
        execute_operation(self, frame, ir)
        if frame.ssa:
            from slither.slithir.interpreter.ssa import after_operation

            after_operation(self, frame, ir)

    # Constructors ------------------------------------------------------------------------

    def construct(self, instance: ContractInstance, args: list[Value], message: Message) -> None:
        contract = instance.contract
        if message.value and not self.accepts_value_on_creation(contract):
            raise Revert(b"", "non-payable constructor received value")
        if self.vyper:
            # Modules are initialized by explicit calls of their __init__
            constructor = self.declared_constructor(contract, contract)
            if constructor is not None:
                self.call(constructor, args, instance, message)
            return
        initializer = contract.get_function_from_signature("slitherConstructorVariables()")
        hierarchy = [*reversed(contract.inheritance), contract]
        if self.legacy:
            # The legacy code generator initializes the state variables of the whole hierarchy,
            # then evaluates the base constructor arguments and runs the constructors; via-IR
            # evaluates the arguments first, then initializes each contract before its
            # constructor runs
            if initializer is not None:
                for current in hierarchy:
                    self.run_initializers(instance, initializer, current, message)
            started = self.start_constructors(instance, args, message)
            for current in hierarchy:
                if current in started:
                    self.finish_constructor(*started[current])
            return
        started = self.start_constructors(instance, args, message)
        for current in hierarchy:
            if initializer is not None:
                self.run_initializers(instance, initializer, current, message)
            if current in started:
                self.finish_constructor(*started[current])

    def accepts_value_on_creation(self, contract: Contract) -> bool:
        """Only the constructor of the created contract decides; solc's implicit one is not
        payable (Vyper accepts value without an `__init__`)."""
        if self.vyper:
            return contract.constructor is None or contract.constructor.payable
        own = contract.constructors_declared
        return own is not None and own.payable

    def declared_constructor(self, contract: Contract, declarer: Contract) -> Function | None:
        for function in contract.functions:
            if function.is_constructor and function.contract_declarer == declarer:
                return function
        return None

    def run_initializers(
        self,
        instance: ContractInstance,
        initializer: Function,
        declarer: Contract,
        message: Message,
    ) -> None:
        """Initialize the state variables declared in `declarer` (in declaration order): each
        initializer runs from the first node lowered from its expression (conditionals and
        short circuits are branches) to the node that writes the variable."""
        for node in _initializer_nodes(initializer, declarer):
            frame = Frame(initializer, instance, message)
            self.run(frame, _lowered_entry(node), until=node.sons[0] if node.sons else None)

    def start_constructors(
        self, instance: ContractInstance, args: list[Value], message: Message
    ) -> dict[Contract, tuple[Frame, Node | None, Node | None]]:
        """Evaluate the arguments of every constructor, as solc does before any constructor runs.

        Following the linearization from the most derived contract, each constructor runs its
        base constructor calls (which include the arguments of the inheritance list), with its
        own arguments known by then; the calls only record the arguments. Each constructor stops
        at its body: the result gives its frame, the node to resume from and the node it stopped
        after (None when it has not started).
        """
        contract = instance.contract
        args_of: dict[Contract, list[Value]] = {contract: args}
        started: dict[Contract, tuple[Frame, Node | None, Node | None]] = {}
        for current in [contract, *contract.inheritance]:
            constructor = self.declared_constructor(contract, current)
            if constructor is None:
                continue
            current_args = args_of.get(current)
            if current_args is None:
                if constructor.parameters:
                    raise InterpreterError(f"no arguments for the {current.name} constructor")
                current_args = []
            frame = self.enter(constructor, current_args, instance, message)
            calls = constructor.explicit_base_constructor_calls_statements
            if not calls:
                started[current] = (frame, frame.function.entry_point, None)
                continue
            last_call = calls[-1].nodes[-1]
            body = last_call.sons[0] if last_call.sons else None
            collected: dict[object, list[Value]] = {}
            frame.base_constructor_args = collected
            stopped_after = self.run(frame, frame.function.entry_point, until=body)
            frame.base_constructor_args = None
            started[current] = (frame, body, stopped_after)
            for base, values in collected.items():
                if isinstance(base, Contract):
                    args_of.setdefault(base, values)
        return started

    def finish_constructor(self, frame: Frame, start: Node | None, pred: Node | None) -> None:
        """Run the rest of a constructor that start_constructors started."""
        if start is None:
            return
        if frame.ssa and pred is not None:
            from slither.slithir.interpreter.ssa import storage_changed

            # The base constructors ran since the frame stopped
            storage_changed(self, frame)
        self.run(frame, start, pred)

    # Variables ---------------------------------------------------------------------------

    def state_ref(self, instance: ContractInstance, var: StateVariable) -> StorageRef:
        var = var.non_ssa_version
        slot, offset = self.compilation_unit.storage_layout_of(instance.contract, var)
        return StorageRef(type_of(var), slot, offset, var.is_transient)

    def initial_local(self, var: Variable) -> Value:
        t = type_of(var)
        if var.is_storage_pointer and not is_value_type(t):
            return StorageRef(t, 0, 0)
        return default_value(t)

    def local_value(self, frame: Frame, var: Variable, value: Value) -> Value:
        """The value `var` holds after `var = value` (copy or alias, by data location)."""
        t = value_type(var.type)
        if t is None or is_value_type(t):
            return coerce(value, t)
        if var.is_storage_pointer:
            if not isinstance(value, StorageRef):
                raise InterpreterError(f"storage pointer {var.name} assigned a memory value")
            return value
        if isinstance(var, TemporaryVariable) and isinstance(value, StorageRef) and not self.vyper:
            # A storage reference returned by a call: the temporary aliases it, a copy happens
            # only once it is assigned to a memory variable
            return value
        if self.vyper:
            # Vyper has no references: assignments copy
            return copy_memory(to_memory_value(frame.storage, value, t))
        if isinstance(var, LocalVariable) and var.location != "calldata" and in_calldata(value):
            # A copy to memory, which reads (and checks) every item
            return copy_memory(value)
        return to_memory_value(frame.storage, value, t)

    def write_local(self, frame: Frame, var: Variable, value: Value) -> None:
        frame.variables[var] = self.local_value(frame, var, value)

    def materialize(self, storage: Storage, value: Value) -> Value:
        if isinstance(value, StorageRef):
            return storage.to_memory(value)
        if isinstance(value, tuple):
            return tuple(self.materialize(storage, item) for item in value)
        return value

    def constant_value(self, constant: Constant) -> Value:
        value = constant.value
        constant_type = constant.type
        if isinstance(value, bool):
            return value
        if isinstance(value, int):
            if constant_type is not None and int_info(constant_type) is not None:
                # Literals are exact: the operation using them gives the result its type
                return value
            return coerce(value, constant_type)
        if not isinstance(value, str):
            raise Unsupported(f"constant {constant}")
        return self._text_constant(constant, value, constant_type)

    def _text_constant(self, constant: Constant, value: str, constant_type: Type | None) -> Value:
        """A constant written as text: a decimal, a string, or bytes in hex."""
        if constant_type is not None and is_decimal(constant_type):
            return int(Decimal(value) * DECIMAL_SCALE)
        string = isinstance(constant_type, ElementaryType) and constant_type.name == "string"
        size = bytes_n(constant_type) if constant_type is not None else None
        data = constant.bytes_value()
        if data is None and self.vyper and not string and value.startswith("0x"):
            # The Vyper frontend gives Bytes literals and method_id() in hex
            data = bytes.fromhex(value[2:])
            if size is not None:
                data = data.rjust(size, b"\0")
        if data is None:
            return BytesValue(value.encode("utf-8"), string)
        if size is not None:
            return data
        return BytesValue(data, string)

    def read_constant(self, frame: Frame, var: Variable) -> Value:
        """A constant read by the operation frame runs. solc evaluates the initializer of a
        constant where it is read, its arithmetic checked or not as the reader's (legacy
        bytecode, and via-IR from 0.8.37: before, via-IR evaluates it in the context of the
        first read its code generator visits, which this does not model)."""
        assert frame.operation is not None
        return self.constant_of(
            frame.instance, frame.message, var, frame.is_checked(frame.operation)
        )

    def constant_of(
        self, instance: ContractInstance, message: Message, var: Variable, checked: bool
    ) -> Value:
        """The value of a constant, its initializer evaluated in checked or unchecked
        arithmetic (constants are pure: one evaluation in each)."""
        key = (var, checked)
        if key in self.constants:
            return self.constants[key]
        node, target = self._constant_initializer(var)
        init_frame = Frame(node.function, instance, message)
        init_frame.checked = checked
        for ir in node.irs:
            self.execute(init_frame, ir)
        self.constants[key] = init_frame.variables[target]
        return self.constants[key]

    def _constant_initializer(self, var: Variable) -> tuple[Node, Variable]:
        """The node of slitherConstructorConstantVariables assigning a contract constant, or the
        one lowering the initializer of a top-level constant (see top_level_initializer), and
        the variable it assigns."""
        if isinstance(var, TopLevelVariable):
            if var not in self._top_level_initializers:
                self._top_level_initializers[var] = top_level_initializer(var)
            return self._top_level_initializers[var]
        if not isinstance(var, StateVariable):
            raise Unsupported(f"constant {var.name} is not a state or top-level variable")
        initializer = var.contract.get_function_from_signature(
            "slitherConstructorConstantVariables()"
        )
        nodes = initializer.nodes if initializer is not None else []
        node = next((n for n in nodes if var in n.state_variables_written), None)
        if node is None:
            raise Unsupported(f"constant {var.canonical_name} has no initializer")
        return node, var

    def read_state(self, frame: Frame, var: StateVariable) -> Value:
        if var.is_constant:
            return self.read_constant(frame, var)
        if var.is_immutable:
            # An immutable read before its assignment holds the zero value, the same one each time
            return frame.instance.immutables.setdefault(var, default_value(type_of(var)))
        return frame.storage.load_ref(self.state_ref(frame.instance, var))

    def write_state(
        self, frame: Frame, var: StateVariable, value: Value, source: Type | None = None
    ) -> None:
        if var.is_immutable:
            frame.instance.immutables[var] = coerce(value, type_of(var))
        else:
            frame.storage.assign(self.state_ref(frame.instance, var), value, source)

    def read(self, frame: Frame, var: object) -> Value:
        from slither.slithir.interpreter.operations import read_variable

        return read_variable(self, frame, var)

    def write(self, frame: Frame, var: object, value: Value, source: Type | None = None) -> None:
        """`var = value`; `source` is the type of the assigned expression, when known."""
        if frame.ssa and isinstance(var, LocalIRVariable | StateIRVariable):
            from slither.slithir.interpreter.ssa import write_version

            write_version(self, frame, var, value, source)
        elif isinstance(var, ReferenceVariable):
            location = frame.location(var)
            if isinstance(location, StorageLocation):
                location.storage.assign(location.ref, value, source)
            else:
                location.store(value)
        elif isinstance(var, StateVariable) and var.is_constant:
            # The initializer of a constant (see constant_of)
            frame.variables[var] = self.materialize(frame.storage, coerce(value, type_of(var)))
        elif isinstance(var, StateVariable):
            self.write_state(frame, var, value, source)
        elif isinstance(var, Variable):
            self.write_local(frame, var, value)
        else:
            raise InterpreterError(f"cannot assign to {var!r}")


def _stack_unknown(function: Function) -> Unsupported:
    return Unsupported(
        f"calls of {function.canonical_name} nested deep enough to overflow the stack, or not "
        "(the words of a frame are not modelled)"
    )


def _init_bytecode(contract: Contract) -> str | None:
    """The creation bytecode of `contract` in hex, as the compiler gave it."""
    unit = contract.compilation_unit.crytic_compile_compilation_unit
    for source_unit in unit.source_units.values():
        if contract.name in source_unit.contracts_names:
            return source_unit.bytecode_init(contract.name)
    return None


def _runtime_bytecode(contract: Contract) -> str | None:
    """The deployed bytecode of `contract` in hex, as the compiler gave it."""
    unit = contract.compilation_unit.crytic_compile_compilation_unit
    for source_unit in unit.source_units.values():
        if contract.name in source_unit.contracts_names:
            return source_unit.bytecode_runtime(contract.name)
    return None


def _initializer_nodes(initializer: Function, declarer: Contract) -> list[Node]:
    """The initializations of the state variables declared in `declarer` (not the nodes lowered
    from the control flow of their expressions)."""
    return [
        node
        for node in initializer.nodes
        if node.type is NodeType.OTHER_ENTRYPOINT
        and node.state_variables_written
        and node.state_variables_written[0].contract == declarer
    ]


def _lowered_entry(node: Node) -> Node:
    """The first of the nodes lowered from the control flow of the node's expression: the one
    no other of them precedes."""
    origin = node.expression_control_flow
    if origin is None:
        return node
    group = [n for n in node.function.nodes if n.expression_control_flow is origin]
    entries = [n for n in group if not any(f.expression_control_flow is origin for f in n.fathers)]
    return entries[0] if entries else node


def top_level_initializer(var: TopLevelVariable) -> tuple[Node, LocalVariable]:
    """The IR of the initializer of a top-level constant, which Slither does not lower: a node
    assigning a local standing for the constant, in a function of its own (as
    slitherConstructorConstantVariables holds the initializers of a contract's constants)."""
    from slither.core.declarations.function import FunctionType
    from slither.core.declarations.function_top_level import FunctionTopLevel
    from slither.core.expressions import AssignmentOperation, AssignmentOperationType, Identifier

    source = var.source_mapping
    if var.expression is None or source is None:
        raise Unsupported(f"constant {var.name} has no initializer")
    compilation_unit = source.compilation_unit
    function = FunctionTopLevel(compilation_unit, var.file_scope)
    function.set_function_type(FunctionType.CONSTRUCTOR_CONSTANT_VARIABLES)
    function.set_visibility(Visibility.INTERNAL)
    function.set_offset(source, compilation_unit)
    node = function.new_node(NodeType.OTHER_ENTRYPOINT, source, function)
    function.entry_point = node
    var_type = var.type
    target = LocalVariable()
    target.name = var.name or "constant"
    target.set_type(var_type)
    target.set_function(function)
    assignment = AssignmentOperation(
        Identifier(target), var.expression, AssignmentOperationType.ASSIGN, var_type
    )
    assignment.set_offset(source, compilation_unit)
    node.add_expression(assignment)
    node.slithir_generation()
    return node, target


def _is_entry_point(function: Function) -> bool:
    if function.visibility not in ("public", "external") or function.is_shadowed:
        return False
    if function.is_constructor or function.is_fallback or function.is_receive:
        return False
    return not function.is_constructor_variables


def _getter_members(var: StateVariable) -> list[tuple[str, Type]]:
    t = unalias(type_of(var))
    while isinstance(t, MappingType | ArrayType):
        if isinstance(t, MappingType):
            t = unalias(t.type_to)
        else:
            t = unalias(t.type)
    struct = struct_of(t)
    if struct is None:
        return []
    return [
        (name, member_type)
        for name, member_type in struct_members(struct)
        if not isinstance(member_type, MappingType | ArrayType)
    ]


def getter_types(var: StateVariable) -> tuple[list[Type], list[Type]]:
    """Parameter and return types of the getter of a public state variable."""
    params: list[Type] = []
    t = unalias(type_of(var))
    while isinstance(t, MappingType | ArrayType):
        if isinstance(t, MappingType):
            params.append(t.type_from)
            t = unalias(t.type_to)
        else:
            params.append(UINT256)
            t = unalias(t.type)
    if struct_of(t) is None:
        return params, [t]
    return params, [member_type for _, member_type in _getter_members(var)]
