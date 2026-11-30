"""Campaigns of the analysis oracles over generated programs and external corpora.

Each case (a generated program, a semantic test in a pipeline, a Vyper snippet) runs in a
forked process with a timeout and gives a `CaseOutcome`: the facts checked, the violations,
and the oracle's precision counters.
"""

import multiprocessing
import random
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from multiprocessing.connection import Connection, wait
from pathlib import Path

from eth_utils.crypto import keccak

from slither.core.declarations.contract import Contract
from slither.slithir.interpreter.difffuzz.corpora import (
    CORPORA,
    fetch,
    semantic_files,
    vyper_snippets,
)
from slither.slithir.interpreter.difffuzz.fuzz import deployable, generated_program
from slither.slithir.interpreter.difffuzz.generator import GeneratorOptions
from slither.slithir.interpreter.difffuzz.oracle import (
    Call,
    CompileError,
    OracleFactory,
    OracleReport,
    check_contract,
    check_file,
    check_source,
)
from slither.slithir.interpreter.difffuzz.points_to_oracle import PointsToOracle
from slither.slithir.interpreter.difffuzz.reentrancy_oracle import ReentrancyOracle
from slither.slithir.interpreter.difffuzz.taint_oracle import TaintOracle
from slither.slithir.interpreter.difffuzz.value_oracle import ValueOracle
from slither.slithir.interpreter.difffuzz.vyper_generator import VyperProgramGenerator


@dataclass(frozen=True)
class OracleSpec:
    factory: OracleFactory
    # The generated programs that exercise the analysis
    options: GeneratorOptions


ORACLES: dict[str, OracleSpec] = {
    "value": OracleSpec(ValueOracle, GeneratorOptions(ssa_stress=True)),
    "taint": OracleSpec(TaintOracle, GeneratorOptions(ssa_stress=True)),
    "reentrancy": OracleSpec(ReentrancyOracle, GeneratorOptions(reentrancy=True)),
    "points-to": OracleSpec(
        PointsToOracle,
        GeneratorOptions(ssa_stress=True, storage_pointers=True, expression_control_flow=False),
    ),
}

OK = "ok"
VIOLATION = "violation"
SKIPPED = "skipped"
CRASH = "crash"


@dataclass
class CaseOutcome:
    case: str
    status: str = OK
    reason: str = ""
    checked: int = 0
    violations: list[str] = field(default_factory=list)
    # Transactions the interpreter could not run (unsupported features, step limits)
    errors: int = 0
    metrics: dict[str, int] = field(default_factory=dict)

    def to_json(self) -> dict[str, object]:
        return dict(asdict(self))


def outcome(case: str, reports: list[OracleReport]) -> CaseOutcome:
    result = CaseOutcome(case)
    metrics: Counter[str] = Counter()
    for report in reports:
        result.checked += report.checked
        result.errors += len(report.errors)
        result.violations += [f"{report.contract}: {v}" for v in report.violations]
        metrics.update(report.metrics)
    result.metrics = dict(metrics)
    if result.violations:
        result.status = VIOLATION
    elif not reports:
        result.status, result.reason = SKIPPED, "no deployable contract"
    return result


# Cases -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class GeneratedCase:
    seed: int
    # A solc version, or "vyper" for the Vyper generator
    version: str
    via_ir: bool = False

    @property
    def name(self) -> str:
        pipeline = "@via-ir" if self.via_ir else ""
        return f"{self.version}:{self.seed}{pipeline}"


@dataclass(frozen=True)
class SemanticCase:
    path: Path
    root: Path
    via_ir: bool | None

    @property
    def name(self) -> str:
        suffix = {None: "", True: "@via-ir", False: "@legacy"}[self.via_ir]
        return self.path.relative_to(self.root).as_posix() + suffix


@dataclass(frozen=True)
class VyperCase:
    name: str
    source: str


@dataclass(frozen=True)
class FileCase:
    path: Path
    version: str
    via_ir: bool = False

    @property
    def name(self) -> str:
        return str(self.path)


Case = GeneratedCase | SemanticCase | VyperCase | FileCase


def run_case(oracle: str, case: Case, transactions: int) -> CaseOutcome:
    spec = ORACLES[oracle]
    try:
        if isinstance(case, GeneratedCase):
            return _run_generated(spec, case, transactions)
        if isinstance(case, SemanticCase):
            return _run_semantic(spec.factory, case, transactions)
        if isinstance(case, FileCase):
            reports = check_file(
                spec.factory, case.path, case.version, 0, transactions, case.via_ir
            )
            return outcome(case.name, reports)
        seed = random.Random(case.name).randrange(1 << 30)
        reports = check_source(spec.factory, case.source, "snippet.vy", "vyper", seed, transactions)
        return outcome(case.name, reports)
    except CompileError as error:
        return CaseOutcome(case.name, SKIPPED, str(error)[:300])
    except Exception as error:  # the case is reported and the campaign goes on
        return CaseOutcome(case.name, CRASH, f"{type(error).__name__}: {error}")


def _run_generated(spec: OracleSpec, case: GeneratedCase, transactions: int) -> CaseOutcome:
    if case.version == "vyper":
        source = VyperProgramGenerator(case.seed).program()
        name = f"fuzz_{case.seed}.vy"
    else:
        source = generated_program(case.seed, case.version, spec.options)
        name = f"fuzz_{case.seed}.sol"
    reports = check_source(
        spec.factory, source, name, case.version, case.seed, transactions, case.via_ir
    )
    return outcome(case.name, [r for r in reports if r.contract != "FuzzBase"])


def _run_semantic(factory: OracleFactory, case: SemanticCase, transactions: int) -> CaseOutcome:
    from slither.slithir.interpreter.difffuzz import semantic
    from slither.slithir.interpreter.difffuzz.isoltest import FormatError, parse_file

    try:
        test = parse_file(case.path)
        settings = semantic.compile_settings(test, case.via_ir)
        with tempfile.TemporaryDirectory(prefix="slithir-oracle-") as directory:
            root = Path(directory).resolve()
            slither = semantic.compile_test(test, settings, root)
            main = semantic._source_path(root, test.main)
            last = semantic._last_contract(slither, main)
            reports = [
                _check_semantic_contract(factory, contract, last, test, transactions)
                for contract in slither.contracts_derived
                if deployable(contract, main)
            ]
    except (FormatError, semantic._Stop) as stop:
        return CaseOutcome(case.name, SKIPPED, str(stop))
    return outcome(case.name, reports)


def _check_semantic_contract(
    factory: OracleFactory, contract: Contract, last: Contract, test: object, transactions: int
) -> OracleReport:
    """The test's own calls go to the contract it deploys, random ones to every contract."""
    from slither.slithir.interpreter.difffuzz.isoltest import CallKind, SemanticTest
    from slither.slithir.interpreter.difffuzz.semantic import isoltest_account

    assert isinstance(test, SemanticTest)
    rng = random.Random(f"{test.path}:{contract.name}")
    calls: list[Call] = []
    deployment = None
    if contract is last:
        sender = isoltest_account(0)
        for call in test.calls:
            if call.kind is CallKind.CONSTRUCTOR:
                deployment = (call.arguments, call.value)
            elif call.kind is CallKind.CALL:
                selector = keccak(text=call.signature)[:4]
                calls.append((sender, selector + call.arguments, call.value))
            elif call.kind is CallKind.LOW_LEVEL:
                calls.append((sender, call.arguments, call.value))
    return check_contract(factory, contract, rng, transactions, calls, deployment)


def corpus_cases(name: str, cache: Path, pipelines: tuple[bool | None, ...]) -> list[Case]:
    corpus = CORPORA[name]
    root = fetch(corpus.repo, cache)
    if corpus.kind == "vyper":
        return [VyperCase(case, source) for case, source in vyper_snippets(root)]
    return [
        SemanticCase(path, root, via_ir) for path in semantic_files(root) for via_ir in pipelines
    ]


# Running cases in forked processes ------------------------------------------------------------


@dataclass
class _Running:
    case: Case
    process: "multiprocessing.process.BaseProcess"
    receiver: Connection
    deadline: float


def _child(run: Callable[[Case], CaseOutcome], case: Case, sender: Connection) -> None:
    sender.send(run(case))
    sender.close()


def _start(run: Callable[[Case], CaseOutcome], case: Case, timeout: float) -> _Running:
    context = multiprocessing.get_context("fork")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_child, args=(run, case, sender), daemon=True)
    process.start()
    sender.close()
    return _Running(case, process, receiver, time.monotonic() + timeout)


def _finish(running: _Running) -> CaseOutcome:
    try:
        if running.receiver.poll():
            result = running.receiver.recv()
            assert isinstance(result, CaseOutcome)
            return result
    except EOFError:
        pass
    finally:
        running.process.kill()
        running.process.join()
        running.receiver.close()
    if time.monotonic() >= running.deadline:
        return CaseOutcome(running.case.name, SKIPPED, "timeout")
    return CaseOutcome(running.case.name, CRASH, f"exit code {running.process.exitcode}")


def _wait_any(running: list[_Running]) -> _Running:
    while True:
        now = time.monotonic()
        for item in running:
            if item.receiver.poll() or not item.process.is_alive() or now >= item.deadline:
                return item
        timeout = min(item.deadline for item in running) - now
        wait([item.receiver for item in running], timeout=max(timeout, 0.01))


def campaign(
    run: Callable[[Case], CaseOutcome], cases: list[Case], jobs: int, timeout: float
) -> Iterator[CaseOutcome]:
    """Run each case in a forked process (results come in completion order)."""
    pending = list(reversed(cases))
    running: list[_Running] = []
    while pending or running:
        while pending and len(running) < max(jobs, 1):
            running.append(_start(run, pending.pop(), timeout))
        finished = _wait_any(running)
        running.remove(finished)
        yield _finish(finished)


def run_structure_case(case: Case) -> CaseOutcome:
    """The structural checks (slither.slithir.utils.structure_check) on a semantic test."""
    from slither.slithir.interpreter.difffuzz import semantic
    from slither.slithir.interpreter.difffuzz.isoltest import FormatError, parse_file
    from slither.slithir.utils.structure_check import check_slither

    if not isinstance(case, SemanticCase):
        return CaseOutcome(case.name, SKIPPED, "structure checks run on semantic tests")
    try:
        test = parse_file(case.path)
        settings = semantic.compile_settings(test, case.via_ir)
        with tempfile.TemporaryDirectory(prefix="slithir-structure-") as directory:
            slither = semantic.compile_test(test, settings, Path(directory).resolve())
            report = check_slither(slither)
    except (FormatError, semantic._Stop) as stop:
        return CaseOutcome(case.name, SKIPPED, str(stop))
    except Exception as error:  # the case is reported and the campaign goes on
        return CaseOutcome(case.name, CRASH, f"{type(error).__name__}: {error}")
    problems = [f"{check}: {p}" for check, found in report.problems.items() for p in found]
    status = VIOLATION if problems else OK
    return CaseOutcome(case.name, status, checked=report.functions, violations=problems)
