"""Run the same transactions through solc bytecode (revm) and the SlithIR interpreter."""

import random
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field

from eth_abi.abi import encode
from eth_utils.crypto import keccak

from slither.core.declarations.contract import Contract
from slither.core.declarations.function import Function
from slither.core.solidity_types.type import Type
from slither.slithir.interpreter.abi import AbiValue, abi_type, signature
from slither.slithir.interpreter.difffuzz.evm import EvmBackend, EvmOutcome
from slither.slithir.interpreter.errors import InterpreterError, StepLimitExceeded, Unsupported
from slither.slithir.interpreter.interpreter import Interpreter, getter_types
from slither.slithir.interpreter.machine import (
    BlockEnv,
    ContractInstance,
    TxResult,
    create_address,
)
from slither.slithir.interpreter.types import (
    bytes_n,
    enum_of,
    fixed_length,
    flag_limit,
    int_info,
    is_flag,
    is_address,
    is_bool,
    is_dynamic_bytes,
    storage_slots,
    struct_members,
    struct_of,
    type_of,
    unalias,
)
from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.function_type import FunctionType
from slither.core.solidity_types.bounded_array_type import BoundedArrayType
from slither.slithir.interpreter.vyper.entry import callables as vyper_callables
from slither.slithir.interpreter.storage import Storage
from slither.slithir.interpreter.vyper.storage import VyperStorage
from slither.slithir.interpreter.vyper.storage import declared_slots as vyper_declared_slots

SENDERS = (0x1000000000000000000000000000000000000001, 0x2000000000000000000000000000000000000002)
INITIAL_BALANCE = 10**24
BLOCK = BlockEnv(prevrandao=12345)


class EvmOutOfGas(Exception):
    """The EVM ran out of gas, which the interpreter does not model."""


@dataclass(frozen=True)
class Mismatch:
    kind: str
    transaction: str
    evm: str
    interpreter: str


@dataclass
class ProgramReport:
    contract: str
    status: str = "ok"
    transactions: int = 0
    # Transactions that reverted in the EVM
    reverts: int = 0
    mismatches: list[Mismatch] = field(default_factory=list)
    reason: str = ""


def contract_bytecode(contract: Contract, libraries: dict[str, int] | None = None) -> bytes | None:
    """Creation bytecode of `contract` linked to `libraries`, or None if it is abstract or
    needs other libraries."""
    unit = contract.compilation_unit.crytic_compile_compilation_unit
    for source_unit in unit.source_units.values():
        if contract.name in source_unit.contracts_names:
            code = source_unit.bytecode_init(contract.name, libraries)
            if code and "__" not in code:
                return bytes.fromhex(code)
    return None


def _linked_libraries(contract: Contract) -> list[Contract]:
    """The libraries whose address the creation code of `contract` needs."""
    unit = contract.compilation_unit.crytic_compile_compilation_unit
    names: set[str] = set()
    for source_unit in unit.source_units.values():
        if contract.name in source_unit.contracts_names:
            names.update(source_unit.libraries_names(contract.name))
    return [c for c in contract.compilation_unit.contracts if c.name in names]


# Random ABI values ---------------------------------------------------------------------------


def _random_int(rng: random.Random, bits: int, signed: bool) -> int:
    low = -(1 << (bits - 1)) if signed else 0
    high = (1 << (bits - 1)) - 1 if signed else (1 << bits) - 1
    edges = [0, 1, 2, high, high - 1, low, low + 1, 3, 7, 100]
    if signed:
        edges += [-1, -2, -100]
    choice = rng.random()
    if choice < 0.5:
        return max(low, min(high, rng.choice(edges)))
    if choice < 0.75:
        return rng.randint(max(low, -300), min(high, 300))
    return rng.randint(low, high)


def _random_scalar(rng: random.Random, t: Type, addresses: list[int]) -> AbiValue | None:
    enum = enum_of(t)
    if enum is not None:
        return rng.randrange(flag_limit(t) if is_flag(t) else len(enum.values))
    info = int_info(t)
    if info is not None:
        return _random_int(rng, info[0], info[1])
    if is_bool(t):
        return rng.random() < 0.5
    if is_address(t):
        return rng.choice(addresses).to_bytes(20, "big")
    if isinstance(t, FunctionType) and t.is_external:
        # An external function is the address of its contract followed by its selector
        return rng.choice(addresses).to_bytes(20, "big") + rng.randbytes(4)
    size = bytes_n(t)
    if size is None:
        return None
    return bytes(rng.choice([0, rng.randrange(256)]) for _ in range(size))


def random_abi_value(rng: random.Random, t: Type, addresses: list[int]) -> AbiValue:
    t = unalias(t)
    scalar = _random_scalar(rng, t, addresses)
    if scalar is not None:
        return scalar
    if is_dynamic_bytes(t):
        return bytes(rng.randrange(32, 127) for _ in range(rng.choice([0, 1, 5, 31, 32, 33, 70])))
    if isinstance(t, ArrayType):
        length = fixed_length(t)
        count = length if length is not None else rng.randint(0, 3)
        if isinstance(t, BoundedArrayType):
            # Sometimes one past the bound, which Vyper rejects
            count = rng.randint(0, t.max_length + (1 if rng.random() < 0.1 else 0))
        return [random_abi_value(rng, t.type, addresses) for _ in range(count)]
    struct = struct_of(t)
    if struct is not None:
        return tuple(random_abi_value(rng, mt, addresses) for _, mt in struct_members(struct))
    raise InterpreterError(f"cannot generate a value of type {t}")


def random_calldata(
    rng: random.Random, name: str, types: list[Type], addresses: list[int]
) -> bytes:
    values = [random_abi_value(rng, t, addresses) for t in types]
    selector = keccak(text=signature(name, types))[:4]
    return selector + encode([abi_type(t) for t in types], values)


# Differential execution --------------------------------------------------------------------


def _describe(result: TxResult) -> str:
    status = "success" if result.success else "revert"
    logs = ";".join(
        f"{log.address:x}:{','.join(t.hex() for t in log.topics)}:{log.data.hex()}"
        for log in result.logs
    )
    return f"{status} 0x{result.output.hex()} logs[{logs}]"


# The interpreter runs the IR (node.irs) or its SSA form (node.irs_ssa)
IR_MODE = "ir"
SSA_MODE = "ssa"


def _compare(transaction: str, evm: TxResult, interp: TxResult, mode: str) -> Mismatch | None:
    if evm.success != interp.success:
        kind = "status"
    elif evm.output != interp.output:
        kind = "return-data" if evm.success else "revert-data"
    elif evm.logs != interp.logs:
        kind = "logs"
    else:
        return None
    if mode != IR_MODE:
        kind = f"{mode}:{kind}"
    return Mismatch(kind, transaction, _describe(evm), _describe(interp))


@dataclass(frozen=True)
class Environment:
    """The chain both engines start from: funded accounts, block and EVM revision."""

    block: BlockEnv = BLOCK
    accounts: tuple[int, ...] = SENDERS
    balance: int = INITIAL_BALANCE
    spec: str = "CANCUN"


# What an interpreter mode did with a transaction: its result, or the error that stopped it
ModeResult = TxResult | InterpreterError


class DifferentialRun:
    """One contract deployed in revm and in the interpreter (once per mode)."""

    def __init__(
        self,
        contract: Contract,
        trace: bool = False,
        modes: tuple[str, ...] = (IR_MODE,),
        env: Environment = Environment(),
    ) -> None:
        self.contract = contract
        self.evm = EvmBackend(env.block, trace=trace, spec=env.spec)
        unit = contract.compilation_unit
        self.interpreters = {
            mode: Interpreter(unit, env.block, ssa=mode == SSA_MODE) for mode in modes
        }
        self.address: int | None = None
        self.reverts = 0
        for account in env.accounts:
            self.evm.set_balance(account, env.balance)
            for interpreter in self.interpreters.values():
                interpreter.world.balances[account] = env.balance

    def create(
        self, contract: Contract, code: bytes, args: bytes, sender: int, value: int = 0
    ) -> tuple[EvmOutcome, dict[str, ModeResult], int]:
        """Create `contract` (creation `code`, ABI-encoded `args`) in every engine."""
        expected = create_address(sender, self.evm.nonce(sender))
        evm_outcome, address = self.evm.deploy(sender, code + args, value)
        if evm_outcome.halt_reason is not None and "Gas" in evm_outcome.halt_reason:
            raise EvmOutOfGas(f"deployment ran out of gas: {evm_outcome.halt_reason}")
        if address is not None and address != expected:
            raise InterpreterError(f"EVM deployed at {address:#x}, expected {expected:#x}")
        results: dict[str, ModeResult] = {}
        for mode, interpreter in self.interpreters.items():
            try:
                with _naming_mode(mode):
                    results[mode], _ = interpreter.deploy(contract, sender, expected, args, value)
            except InterpreterError as error:
                results[mode] = error
        return evm_outcome, results, expected

    def deploy(self, code: bytes, args: bytes = b"") -> Mismatch | None:
        evm_outcome, results, address = self.create(self.contract, code, args, SENDERS[0])
        self.address = address if evm_outcome.result.success else None
        return _first_mismatch("constructor", evm_outcome.result, results)

    def execute(
        self, label: str, sender: int, data: bytes, value: int = 0
    ) -> tuple[EvmOutcome, dict[str, ModeResult]]:
        """Send a transaction to the contract in every engine."""
        assert self.address is not None
        evm_outcome = self.evm.transact(sender, self.address, data, value)
        if evm_outcome.halt_reason is not None and "Gas" in evm_outcome.halt_reason:
            raise EvmOutOfGas(f"{label} ran out of gas in the EVM")
        if not evm_outcome.result.success:
            self.reverts += 1
        results: dict[str, ModeResult] = {}
        for mode, interpreter in self.interpreters.items():
            try:
                with _naming_mode(mode):
                    results[mode] = interpreter.transact(sender, self.address, data, value)
            except InterpreterError as error:
                results[mode] = error
        return evm_outcome, results

    def transact(self, label: str, sender: int, data: bytes, value: int = 0) -> Mismatch | None:
        evm_outcome, results = self.execute(label, sender, data, value)
        return _first_mismatch(label, evm_outcome.result, results)

    def compare_storage(self, after: str) -> list[Mismatch]:
        mismatches: list[Mismatch] = []
        for mode, interpreter in self.interpreters.items():
            kind = "storage" if mode == IR_MODE else f"{mode}:storage"
            for address, instance in interpreter.world.instances.items():
                slots = set(instance.storage.words) | self.evm.stored_slots
                slots |= _declared_slots(interpreter, instance)
                unspecified = _unspecified_bits(instance.storage)
                for slot in sorted(slots):
                    expected = self.evm.storage(address, slot)
                    actual = instance.storage.load(slot)
                    if (expected ^ actual) & ~unspecified.get(slot, 0):
                        where = f"{after}: storage {address:x}[{slot:#x}]"
                        mismatches.append(Mismatch(kind, where, hex(expected), hex(actual)))
        return mismatches


def _unspecified_bits(storage: Storage) -> dict[int, int]:
    """The bits of storage words whose value the language leaves unspecified."""
    return storage.unspecified if isinstance(storage, VyperStorage) else {}


def _first_mismatch(label: str, evm: TxResult, results: dict[str, ModeResult]) -> Mismatch | None:
    """The first mode that disagrees with the EVM; an interpreter error is raised again."""
    for mode, result in results.items():
        if isinstance(result, InterpreterError):
            raise result
        mismatch = _compare(label, evm, result, mode)
        if mismatch is not None:
            return mismatch
    return None


@contextmanager
def _naming_mode(mode: str) -> Generator[None]:
    """Failures of an interpreter mode other than the IR name the mode."""
    try:
        yield
    except InterpreterError as error:
        if mode == IR_MODE:
            raise
        raise type(error)(f"{mode}: {error}") from error


# The most slots of one variable that compare_storage checks even when neither side wrote them
_MAX_DECLARED_SLOTS = 1 << 12


def _declared_slots(interpreter: Interpreter, instance: ContractInstance) -> set[int]:
    """Every slot statically occupied by the state variables of the instance."""
    if interpreter.vyper:
        return vyper_declared_slots(instance.contract)
    slots: set[int] = set()
    for var in instance.contract.storage_variables_ordered:
        ref = interpreter.state_ref(instance, var)
        count = storage_slots(ref.type)
        # A larger variable (`uint8[erc7201("x")]` spans 2**251 slots) is compared on the slots
        # either side wrote: its slots would not fit in memory
        if count <= _MAX_DECLARED_SLOTS:
            slots.update(range(ref.slot, ref.slot + count))
    return slots


def callable_entries(contract: Contract) -> list[tuple[str, list[Type], bool]]:
    """(name, parameter types, payable) of each public function and getter."""
    if contract.compilation_unit.is_vyper:
        return vyper_callables(contract)
    entries: list[tuple[str, list[Type], bool]] = []
    for function in contract.functions:
        if _is_public(function):
            entries.append(
                (function.name, [type_of(p) for p in function.parameters], function.payable)
            )
    for var in contract.state_variables:
        if var.visibility == "public" and var.name is not None:
            entries.append((var.name, getter_types(var)[0], False))
    return entries


def _is_public(function: Function) -> bool:
    if function.visibility not in ("public", "external") or function.is_shadowed:
        return False
    special = function.is_constructor or function.is_fallback or function.is_receive
    return not special and not function.is_constructor_variables


def _deploy_args(rng: random.Random, contract: Contract, addresses: list[int]) -> bytes:
    constructor = contract.constructor
    if constructor is None or not constructor.parameters:
        return b""
    types = [type_of(p) for p in constructor.parameters]
    values = [random_abi_value(rng, t, addresses) for t in types]
    return encode([abi_type(t) for t in types], values)


def _run_transactions(
    run: DifferentialRun, rng: random.Random, report: ProgramReport, count: int, every: bool
) -> None:
    """`count` transactions to random entries, after one to each entry when `every`."""
    entries = callable_entries(run.contract)
    if not entries or run.address is None:
        return
    addresses = [*SENDERS, run.address, 0]
    planned = entries if every else []
    for index in range(len(planned) + count):
        name, types, payable = planned[index] if index < len(planned) else rng.choice(entries)
        data = random_calldata(rng, name, types, addresses)
        value = rng.choice([0, 0, 0, 1000]) if payable else 0
        label = f"{name}#{index}"
        mismatch = run.transact(label, rng.choice(SENDERS), data, value)
        report.transactions += 1
        report.reverts = run.reverts
        if mismatch is not None:
            report.mismatches.append(mismatch)
            return
        report.mismatches += run.compare_storage(label)
        if report.mismatches:
            return


def _deploy_and_run(
    run: DifferentialRun,
    code: bytes,
    rng: random.Random,
    report: ProgramReport,
    count: int,
    every: bool,
) -> None:
    mismatch = run.deploy(code, _deploy_args(rng, run.contract, list(SENDERS)))
    if mismatch is not None:
        report.mismatches.append(mismatch)
        return
    report.mismatches += run.compare_storage("constructor")
    if not report.mismatches:
        _run_transactions(run, rng, report, count, every)


def _deploy_libraries(run: DifferentialRun, libraries: list[Contract]) -> dict[str, int]:
    """Deploy `libraries` (which link no library) in every engine: their addresses."""
    addresses: dict[str, int] = {}
    for library in libraries:
        code = contract_bytecode(library)
        if code is None:
            continue
        evm_outcome, _, address = run.create(library, code, b"", SENDERS[0])
        if evm_outcome.result.success:
            addresses[library.name] = address
    return addresses


def run_contract(
    contract: Contract,
    rng: random.Random,
    transactions: int = 20,
    trace: bool = False,
    ssa: bool = False,
    *,
    every: bool = False,
) -> ProgramReport:
    """Deploy `contract` in both engines, send random transactions and compare everything.

    With `ssa`, the interpreter also runs the SSA form, which must agree too. With `every`, each
    public function is called once before the random transactions.
    """
    report = ProgramReport(contract.name)
    libraries = _linked_libraries(contract)
    if contract_bytecode(contract) is None and not libraries:
        report.status, report.reason = "skipped", "no linkable bytecode"
        return report
    try:
        run = DifferentialRun(contract, trace, (IR_MODE, SSA_MODE) if ssa else (IR_MODE,))
        code = contract_bytecode(contract, _deploy_libraries(run, libraries))
        if code is None:
            report.status, report.reason = "skipped", "no linkable bytecode"
            return report
        _deploy_and_run(run, code, rng, report, transactions, every)
    except Unsupported as error:
        report.status, report.reason = "unsupported", str(error)
    except (StepLimitExceeded, EvmOutOfGas) as error:
        report.status, report.reason = "skipped", str(error)
    except InterpreterError as error:
        report.status, report.reason = "interpreter-error", str(error)
    except Exception as error:  # reported as a crash so that a corpus run covers every contract
        report.status, report.reason = "crash", f"{type(error).__name__}: {error}"
    if report.mismatches:
        report.status = "mismatch"
    return report
