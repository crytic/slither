"""Replay solc semantic tests through the SlithIR interpreter and revm.

The expectations of a test (see `isoltest`) are an oracle that does not depend on bytecode: each
call is sent to the contract compiled by solc and run in revm, and to the interpreter (on the IR
and, with `ssa`, on the SSA form). The interpreter must agree with revm; revm must agree with the
expectation, otherwise this harness does not reproduce isoltest (its environment or format).
"""

import dataclasses
import random
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from crytic_compile import CryticCompile, InvalidCompilation
from eth_utils.crypto import keccak

from slither import Slither
from slither.core.declarations.contract import Contract
from slither.slithir.interpreter.difffuzz.evm import EvmError, EvmOutcome
from slither.slithir.interpreter.difffuzz.fuzz import solc_path
from slither.slithir.interpreter.difffuzz.harness import (
    IR_MODE,
    SSA_MODE,
    DifferentialRun,
    Environment,
    EvmOutOfGas,
    ModeResult,
    run_contract,
)
from slither.slithir.interpreter.difffuzz.isoltest import (
    CallKind,
    ExpectedCall,
    ExpectedEvent,
    FormatError,
    SemanticTest,
    parse_file,
)
from slither.slithir.interpreter.errors import InterpreterError, StepLimitExceeded, Unsupported
from slither.slithir.interpreter.machine import BlockEnv, Log, TxResult

PASS = "pass"
DIVERGENCE = "divergence"
UNSUPPORTED = "unsupported"
FORMAT_GAP = "format-gap"
SKIPPED = "skipped"
CRASH = "crash"

# The solc release whose semantic tests (tag v0.8.39) this harness replays
SOLC_VERSION = "0.8.39"
DEFAULT_EVM_VERSION = "osaka"
EVM_VERSIONS = (
    "homestead",
    "tangerineWhistle",
    "spuriousDragon",
    "byzantium",
    "constantinople",
    "petersburg",
    "istanbul",
    "berlin",
    "london",
    "paris",
    "shanghai",
    "cancun",
    "prague",
    "osaka",
)
# Older revisions than byzantium have no REVERT, which every test relies on
OLDEST_EVM_VERSION = "byzantium"


def isoltest_account(index: int) -> int:
    """The address of isoltest's account `index` (account 0 sends every transaction)."""
    return 0x1212121212121212121212121212120000000012 + index * 0x1000


# isoltest's EVMHost environment (test/EVMHost.cpp); the block number and timestamp differ
ISOLTEST_ENV = Environment(
    block=BlockEnv(
        coinbase=0x7878787878787878787878787878787878787878,
        chain_id=1,
        gas_limit=20_000_000,
        prevrandao=0xA86C2E601B6C44EB4848F7D23D9DF3113FBCAC42041C49CBED5000CB4F118777,
    ),
    accounts=tuple(isoltest_account(i) for i in range(10)),
    balance=1 << 100,
)


@dataclass
class SemanticReport:
    path: str
    status: str = PASS
    reason: str = ""
    calls: int = 0
    # Calls on which revm itself disagrees with the expectation: the harness does not reproduce
    # isoltest there (block numbers, gas, ...), so these calls only compare revm and interpreter
    oracle_gaps: list[str] = field(default_factory=list)
    # Status of a run of random transactions on the same contract (the difffuzz path)
    fuzz: str = ""
    fuzz_reason: str = ""


class _Stop(Exception):
    """Ends the replay of a test with a status."""

    def __init__(self, status: str, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


# Settings ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CompileSettings:
    via_ir: bool
    evm_version: str
    revert_strings: str


def _evm_version(constraint: str) -> str:
    """The newest EVM version (at most solc's default) that satisfies `>=x`, `<x`, `=x`, ..."""
    if not constraint:
        return DEFAULT_EVM_VERSION
    operator = constraint.rstrip("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
    name = constraint[len(operator) :]
    if name not in EVM_VERSIONS:
        raise _Stop(SKIPPED, f"EVM version {name!r} is not supported by the harness")
    bound = EVM_VERSIONS.index(name)
    usable = range(
        EVM_VERSIONS.index(OLDEST_EVM_VERSION), EVM_VERSIONS.index(DEFAULT_EVM_VERSION) + 1
    )
    checks = {
        ">=": lambda i: i >= bound,
        ">": lambda i: i > bound,
        "<=": lambda i: i <= bound,
        "<": lambda i: i < bound,
        "=": lambda i: i == bound,
        "!": lambda i: i != bound,
    }
    if operator not in checks:
        raise _Stop(FORMAT_GAP, f"EVMVersion constraint {constraint!r}")
    candidates = [i for i in usable if checks[operator](i)]
    if not candidates:
        raise _Stop(SKIPPED, f"no EVM version from {OLDEST_EVM_VERSION} satisfies {constraint}")
    return EVM_VERSIONS[max(candidates)]


def compile_settings(test: SemanticTest, via_ir: bool | None = None) -> CompileSettings:
    """The settings of `test` in a pipeline: via-IR or legacy, or None for the test's own
    (via-IR unless the test is legacy only). A pipeline the test excludes skips it."""
    settings = test.settings
    if settings.get("bytecodeFormat", "legacy") not in ("legacy", ">=legacy"):
        raise _Stop(SKIPPED, f"bytecode format {settings['bytecodeFormat']}")
    # "also" (both pipelines), "true" (via-IR only) or "false" (legacy only)
    allowed = settings.get("compileViaYul", "also")
    if via_ir is None:
        via_ir = allowed != "false" and settings.get("ABIEncoderV1Only") != "true"
    elif allowed != "also" and via_ir != (allowed == "true"):
        raise _Stop(SKIPPED, f"the test runs only {pipeline_name(allowed == 'true')}")
    if via_ir and settings.get("ABIEncoderV1Only") == "true":
        raise _Stop(SKIPPED, "ABI coder v1 only (removed from via-IR)")
    evm_version = _evm_version(settings.get("EVMVersion", ""))
    return CompileSettings(via_ir, evm_version, settings.get("revertStrings", "default"))


def pipeline_name(via_ir: bool) -> str:
    return "via-IR" if via_ir else "with the legacy code generator"


def revm_spec(evm_version: str) -> str:
    names = {"tangerineWhistle": "TANGERINE", "spuriousDragon": "SPURIOUS_DRAGON", "paris": "MERGE"}
    return names.get(evm_version, evm_version.upper())


# Compilation ---------------------------------------------------------------------------------


def _source_path(directory: Path, name: str) -> Path:
    path = (directory / (name or "test.sol")).resolve()
    if directory.resolve() not in path.parents:
        raise _Stop(FORMAT_GAP, f"source name {name!r} escapes the test directory")
    return path


def _external_sources(test: SemanticTest) -> dict[str, str]:
    sources: dict[str, str] = {}
    for entry in test.external_sources:
        name, _, target = entry.partition("=")
        name, target = name.strip(), (target or name).strip()
        file = test.path.parent / target
        if not file.is_file():
            raise _Stop(FORMAT_GAP, f"external source {target} not found")
        sources[name] = file.read_text(encoding="utf-8")
    return sources


def _write_sources(test: SemanticTest, directory: Path) -> Path:
    for name, content in {**_external_sources(test), **test.sources}.items():
        path = _source_path(directory, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return _source_path(directory, test.main)


def _solc_args(settings: CompileSettings, directory: Path) -> str:
    args = [f"--evm-version {settings.evm_version}", f"--base-path {directory}"]
    if settings.via_ir:
        # The optimizer avoids "stack too deep" in the Yul code; it preserves the semantics
        args += ["--via-ir", "--optimize"]
    if settings.revert_strings != "default":
        args.append(f"--revert-strings {settings.revert_strings}")
    return " ".join(args)


def compile_test(test: SemanticTest, settings: CompileSettings, directory: Path) -> Slither:
    main = _write_sources(test, directory)
    try:
        compilation = CryticCompile(
            main.relative_to(directory).as_posix(),
            solc=solc_path(SOLC_VERSION),
            solc_args=_solc_args(settings, directory),
            solc_working_dir=directory.as_posix(),
            compile_force_framework="solc",
        )
    except InvalidCompilation as failure:
        raise _Stop(SKIPPED, f"compile error: {str(failure).strip()[:300]}") from failure
    try:
        return Slither(compilation)
    except Exception as error:  # a crash of Slither on valid code is a bug to report
        raise _Stop(CRASH, f"slither: {type(error).__name__}: {error}") from error


def _last_contract(slither: Slither, main: Path) -> Contract:
    """isoltest deploys the last contract of the main source."""
    candidates: list[tuple[int, Contract]] = []
    for contract in slither.contracts:
        source = contract.source_mapping
        if source is not None and Path(source.filename.absolute).resolve() == main.resolve():
            candidates.append((source.start, contract))
    if not candidates:
        raise _Stop(FORMAT_GAP, "no contract in the main source")
    return max(candidates, key=lambda candidate: candidate[0])[1]


def _contract_named(slither: Slither, name: str) -> Contract:
    for contract in slither.contracts:
        if contract.name == name:
            return contract
    raise _Stop(FORMAT_GAP, f"library {name} not found")


def _creation_code(contract: Contract, libraries: dict[str, int]) -> bytes:
    unit = contract.compilation_unit.crytic_compile_compilation_unit
    for source_unit in unit.source_units.values():
        if contract.name in source_unit.contracts_names:
            code = source_unit.bytecode_init(contract.name, libraries)
            if "__" in code:
                raise _Stop(FORMAT_GAP, f"{contract.name} links a library that is not deployed")
            if code:
                return bytes.fromhex(code)
    raise _Stop(SKIPPED, f"{contract.name} has no creation code")


# Comparison ----------------------------------------------------------------------------------


def _event_matches(expected: ExpectedEvent, log: Log, contract_address: int) -> bool:
    emitter = contract_address if expected.emitter is None else expected.emitter
    topics = expected.topics
    if expected.signature is not None:
        topics = (keccak(text=expected.signature), *topics)
    return log.address == emitter and log.topics == topics and log.data == expected.data


def expectation_mismatch(call: ExpectedCall, result: TxResult, contract_address: int) -> str:
    """Why `result` is not the outcome `call` expects ("" when it is)."""
    if result.success == call.failure:
        status = "revert" if call.failure else "success"
        return f"expected {status}, got 0x{result.output.hex()}"
    if call.kind is not CallKind.CONSTRUCTOR and result.output != call.output:
        return f"expected 0x{call.output.hex()}, got 0x{result.output.hex()}"
    if len(call.events) != len(result.logs) or not all(
        _event_matches(expected, log, contract_address)
        for expected, log in zip(call.events, result.logs, strict=True)
    ):
        return f"expected {len(call.events)} events, got {_describe_logs(result.logs)}"
    return ""


def _describe_logs(logs: tuple[Log, ...]) -> str:
    return (
        "["
        + "; ".join(
            f"{log.address:#x} {[t.hex() for t in log.topics]} 0x{log.data.hex()}" for log in logs
        )
        + "]"
    )


def _describe(result: TxResult) -> str:
    status = "success" if result.success else "revert"
    return f"{status} 0x{result.output.hex()} logs{_describe_logs(result.logs)}"


# Replay --------------------------------------------------------------------------------------


class Replay:
    """The calls of a test, sent to revm and to the interpreter."""

    def __init__(
        self, test: SemanticTest, slither: Slither, main: Path, settings: CompileSettings, ssa: bool
    ) -> None:
        self.test = test
        self.slither = slither
        self.contract = _last_contract(slither, main)
        env = dataclasses.replace(ISOLTEST_ENV, spec=revm_spec(settings.evm_version))
        modes = (IR_MODE, SSA_MODE) if ssa else (IR_MODE,)
        trace = any(call.signature == "storageEmpty" for call in test.calls)
        self.run = DifferentialRun(self.contract, trace, modes, env)
        self.libraries: dict[str, int] = {}
        self.sender = isoltest_account(0)
        self.exact_revert_data = settings.revert_strings == "default"
        self.report = SemanticReport(str(test.path))

    def replay(self) -> SemanticReport:
        for call in self.test.calls:
            if call.kind is CallKind.LIBRARY:
                self._library(call)
                continue
            if self.run.address is None:
                self._deploy(call if call.kind is CallKind.CONSTRUCTOR else None)
                if call.kind is CallKind.CONSTRUCTOR:
                    continue
            self._call(call)
        return self.report

    def _library(self, call: ExpectedCall) -> None:
        if self.run.address is not None:
            raise _Stop(FORMAT_GAP, f"line {call.line}: library deployed after the contract")
        library = _contract_named(self.slither, call.signature)
        code = _creation_code(library, self.libraries)
        evm, results, address = self.run.create(library, code, b"", self.sender)
        self._check(call, evm, results, address)
        self.libraries[library.name] = address

    def _deploy(self, call: ExpectedCall | None) -> None:
        # Without a constructor call, isoltest deploys without arguments and expects success
        call = call or ExpectedCall(CallKind.CONSTRUCTOR, "constructor()", line=0)
        code = _creation_code(self.contract, self.libraries)
        evm, results, address = self.run.create(
            self.contract, code, call.arguments, self.sender, call.value
        )
        self._check(call, evm, results, address)
        self.run.address = address if evm.result.success else None
        self._compare_storage("constructor")
        if self.run.address is None:
            raise _Stop(PASS, "the constructor reverted as expected")

    def _call(self, call: ExpectedCall) -> None:
        if call.kind is CallKind.BUILTIN:
            self._builtin(call)
            return
        data = call.arguments
        if call.kind is CallKind.CALL:
            data = keccak(text=call.signature)[:4] + data
        evm, results = self.run.execute(f"line {call.line}", self.sender, data, call.value)
        assert self.run.address is not None
        self._check(call, evm, results, self.run.address)
        self._compare_storage(f"line {call.line}")

    def _check(
        self, call: ExpectedCall, evm: EvmOutcome, results: dict[str, ModeResult], address: int
    ) -> None:
        self.report.calls += 1
        for mode, result in results.items():
            if isinstance(result, Unsupported):
                raise _Stop(UNSUPPORTED, str(result))
            if isinstance(result, StepLimitExceeded):
                raise _Stop(SKIPPED, str(result))
            if isinstance(result, InterpreterError):
                raise _Stop(DIVERGENCE, f"line {call.line}: interpreter error: {result}")
            if not self._agree(evm.result, result):
                where = f"line {call.line} ({mode})"
                raise _Stop(
                    DIVERGENCE,
                    f"{where}: revm {_describe(evm.result)} / interpreter {_describe(result)}",
                )
        gap = expectation_mismatch(call, evm.result, self.run.address or address)
        if gap:
            self.report.oracle_gaps.append(f"line {call.line} ({call.signature}): {gap}")

    def _agree(self, evm: TxResult, interpreter: TxResult) -> bool:
        """The interpreter models solc's default revert strings: with other `revertStrings`
        settings, only the status of reverting calls is compared."""
        if not (self.exact_revert_data or evm.success or interpreter.success):
            return True
        return evm == interpreter

    def _compare_storage(self, after: str) -> None:
        mismatches = self.run.compare_storage(after)
        if mismatches:
            first = mismatches[0]
            raise _Stop(
                DIVERGENCE,
                f"{first.kind} {first.transaction}: revm {first.evm} / interpreter "
                f"{first.interpreter}",
            )

    def _builtin(self, call: ExpectedCall) -> None:
        name = call.signature
        if name == "account":
            index = int(call.argument_texts[0])
            self.sender = isoltest_account(index)
            outputs = [self.sender.to_bytes(32, "big")] * 2
        elif name == "balance":
            outputs = self._balances(call)
        elif name == "storageEmpty":
            outputs = self._storage_empty()
        else:
            return
        self.report.calls += 1
        evm, interpreter = outputs
        if evm != interpreter:
            raise _Stop(
                DIVERGENCE, f"line {call.line}: {name} revm 0x{evm.hex()} / 0x{interpreter.hex()}"
            )
        if evm != call.output:
            self.report.oracle_gaps.append(f"line {call.line} ({name}): got 0x{evm.hex()}")

    def _balances(self, call: ExpectedCall) -> list[bytes]:
        assert self.run.address is not None
        address = int(call.argument_texts[0], 16) if call.argument_texts else self.run.address
        evm = int(self.run.evm.evm.get_balance("0x" + address.to_bytes(20, "big").hex()))
        balances = {
            interpreter.world.balances.get(address, 0)
            for interpreter in self.run.interpreters.values()
        }
        interpreter = balances.pop() if len(balances) == 1 else -1
        return [evm.to_bytes(32, "big"), (interpreter % (1 << 256)).to_bytes(32, "big")]

    def _storage_empty(self) -> list[bytes]:
        assert self.run.address is not None
        address = self.run.address
        evm = all(self.run.evm.storage(address, slot) == 0 for slot in self.run.evm.stored_slots)
        interpreter = all(
            all(word == 0 for word in interpreter.storage_of(address).words.values())
            for interpreter in self.run.interpreters.values()
        )
        return [int(evm).to_bytes(32, "big"), int(interpreter).to_bytes(32, "big")]


@contextmanager
def _directory() -> Generator[Path]:
    with tempfile.TemporaryDirectory(prefix="slithir-semantic-") as directory:
        yield Path(directory).resolve()


def run_semantic_test(
    path: Path, ssa: bool = False, fuzz_transactions: int = 0, via_ir: bool | None = None
) -> SemanticReport:
    """Replay the semantic test at `path`; with `fuzz_transactions`, also send that many random
    transactions to a fresh deployment of the contract (the difffuzz path). `via_ir` chooses the
    pipeline (see compile_settings); SlithIR follows the pipeline it was compiled with."""
    report = SemanticReport(str(path))
    try:
        test = parse_file(path)
        settings = compile_settings(test, via_ir)
        with _directory() as directory:
            slither = compile_test(test, settings, directory)
            main = _source_path(directory, test.main)
            replay = Replay(test, slither, main, settings, ssa)
            report = replay.report
            _replay(replay)
            # Random transactions compare revert data exactly, which needs default revert strings
            if fuzz_transactions and replay.exact_revert_data:
                _fuzz(report, replay.contract, fuzz_transactions, ssa)
    except FormatError as error:
        report.status, report.reason = FORMAT_GAP, f"parse: {error}"
    except _Stop as stop:
        report.status, report.reason = stop.status, stop.reason
    if report.status == PASS and report.oracle_gaps:
        report.status, report.reason = FORMAT_GAP, report.oracle_gaps[0]
    return report


def _replay(replay: Replay) -> None:
    try:
        replay.replay()
    except _Stop as stop:
        if stop.status != PASS:
            raise
    except (EvmOutOfGas, StepLimitExceeded) as error:
        raise _Stop(SKIPPED, str(error)) from error
    except EvmError as error:
        raise _Stop(FORMAT_GAP, f"revm refused a transaction: {error}") from error
    except Exception as error:  # reported so that a corpus run covers every test
        raise _Stop(CRASH, f"{type(error).__name__}: {error}") from error


def _fuzz(report: SemanticReport, contract: Contract, transactions: int, ssa: bool) -> None:
    rng = random.Random(f"semantic:{report.path}")
    fuzz = run_contract(contract, rng, transactions, ssa=ssa)
    report.fuzz = fuzz.status
    report.fuzz_reason = fuzz.reason or (str(fuzz.mismatches[0]) if fuzz.mismatches else "")
