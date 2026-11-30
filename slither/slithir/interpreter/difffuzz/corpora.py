"""External test corpora, fetched at pinned commits, replayed through the interpreter.

* solidity: solc's semantic tests, replayed against their expectations (`semantic`);
* vyper-0.4.3, vyper-0.5.0b3: the contracts of Vyper's functional codegen tests, extracted from
  the Python test files and run differentially against revm with random transactions;
* evm-corpus: the Solidity sources of https://github.com/0xalpharush/evm-corpus (semantic tests
  with their expectations), replayed like solc's semantic tests.

Nothing is vendored: `fetch` makes a shallow checkout of the pinned commit in a cache directory.
"""

import ast
import multiprocessing
import os
import random
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from multiprocessing.connection import Connection, wait
from pathlib import Path
from typing import Generic, TypeVar, cast

from slither.slithir.interpreter.difffuzz.fuzz import run_file
from slither.slithir.interpreter.difffuzz.harness import ProgramReport
from slither.slithir.interpreter.difffuzz.semantic import (
    CRASH,
    DIVERGENCE,
    FORMAT_GAP,
    PASS,
    SKIPPED,
    UNSUPPORTED,
    run_semantic_test,
)

CACHE_ENV = "SLITHIR_CORPORA_DIR"

T = TypeVar("T")
R = TypeVar("R")


@dataclass(frozen=True)
class PinnedRepo:
    url: str
    commit: str
    # The directory of the repository that holds the corpus
    subdir: str


@dataclass(frozen=True)
class Corpus:
    name: str
    repo: PinnedRepo
    # "semantic": isoltest files with expectations; "vyper": Python files embedding contracts
    kind: str
    # Vyper compiler release the corpus is written for ("" for Solidity)
    vyper: str = ""


SOLIDITY_TESTS = PinnedRepo(
    "https://github.com/ethereum/solidity",
    "ce47f2c8e97779e7df8b844648d3c14f6e4af292",  # v0.8.39
    "test/libsolidity/semanticTests",
)
CORPORA = {
    corpus.name: corpus
    for corpus in (
        Corpus("solidity", SOLIDITY_TESTS, "semantic"),
        Corpus(
            "vyper-0.4.3",
            PinnedRepo(
                "https://github.com/vyperlang/vyper",
                "bff19ea204059290da652854cd634abef10f6c43",  # v0.4.3
                "tests/functional/codegen",
            ),
            "vyper",
            "0.4.3",
        ),
        Corpus(
            "vyper-0.5.0b3",
            PinnedRepo(
                "https://github.com/vyperlang/vyper",
                "9eef9b5d63108917cced25195bd3189c8e8668e9",  # 0.5.0b3
                "tests/functional/codegen",
            ),
            "vyper",
            "0.5.0b3",
        ),
        Corpus(
            "evm-corpus",
            PinnedRepo(
                "https://github.com/0xalpharush/evm-corpus",
                "c583fcf54175627e3eb7effd0607181ef9df67ae",
                "sol",
            ),
            "semantic",
        ),
    )
}


def cache_directory() -> Path:
    configured = os.environ.get(CACHE_ENV)
    if configured is not None:
        return Path(configured)
    return Path.home() / ".cache" / "slither" / "corpora"


def _git(directory: Path, *args: str) -> None:
    process = subprocess.run(["git", "-C", str(directory), *args], capture_output=True, text=True)
    if process.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed in {directory}: {process.stderr.strip()} "
            f"(a private repository needs git credentials; or place the corpus in {CACHE_ENV})"
        )


def fetch(repo: PinnedRepo, cache: Path) -> Path:
    """A checkout of `repo.subdir` at `repo.commit` (shallow and sparse), reused when present.

    The checkout is made in a temporary directory and renamed into place, so processes fetching
    the same corpus at once (pytest-xdist workers) never see a partial one.
    """
    name = repo.url.rstrip("/").rsplit("/", 1)[-1]
    checkout = cache / f"{name}-{repo.commit[:12]}-{repo.subdir.replace('/', '_')}"
    corpus = checkout / repo.subdir
    if corpus.is_dir():
        return corpus
    # What an interrupted fetch of an older version, which was not atomic, left
    shutil.rmtree(checkout, ignore_errors=True)
    cache.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f"{checkout.name}.", dir=cache))
    try:
        _clone(repo, staging)
        try:
            staging.rename(checkout)
        except OSError:
            # Another process put its checkout in place first
            if not corpus.is_dir():
                raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return corpus


def _clone(repo: PinnedRepo, directory: Path) -> None:
    _git(directory, "init", "-q")
    _git(directory, "remote", "add", "origin", repo.url)
    _git(directory, "sparse-checkout", "set", repo.subdir)
    _git(directory, "fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", repo.commit)
    _git(directory, "checkout", "-q", "FETCH_HEAD")
    if not (directory / repo.subdir).is_dir():
        raise FileNotFoundError(f"{repo.subdir} is not in {repo.url} at {repo.commit}")


# Test cases ----------------------------------------------------------------------------------


def semantic_files(root: Path) -> list[Path]:
    """The test files under `root`; isoltest skips directories starting with `_` (support files
    of other tests), and hidden files (such as macOS's `._` metadata) are not tests."""
    return sorted(
        path
        for path in root.rglob("*.sol")
        if not any(part.startswith(("_", ".")) for part in path.relative_to(root).parts)
    )


def _is_contract(text: str) -> bool:
    return "@external" in text or "@deploy" in text or "def __init__" in text


def vyper_snippets(root: Path) -> Iterator[tuple[str, str]]:
    """(identifier, source) of each Vyper contract written as a plain string in the Python test
    files under `root` (f-strings and formatted templates are left out)."""
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        relative = path.relative_to(root).with_suffix("").as_posix()
        # The literal parts of an f-string are constants too, but not whole contracts
        templated = {
            id(part)
            for node in ast.walk(tree)
            if isinstance(node, ast.JoinedStr)
            for part in node.values
        }
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            if id(node) in templated:
                continue
            if _is_contract(node.value) and "{" not in node.value:
                yield f"{relative}:{node.lineno}", node.value


# Results -------------------------------------------------------------------------------------


@dataclass
class CaseResult:
    corpus: str
    case: str
    status: str
    reason: str = ""
    # The random-transaction run (difffuzz path) on the same contract, when there is one
    fuzz: str = ""
    fuzz_reason: str = ""


# The categories of a difffuzz report
_FUZZ_STATUS = {
    "ok": PASS,
    "mismatch": DIVERGENCE,
    "interpreter-error": DIVERGENCE,
    "crash": CRASH,
    "unsupported": UNSUPPORTED,
    "compile-error": SKIPPED,
    "skipped": SKIPPED,
}
_SEVERITY = (CRASH, DIVERGENCE, UNSUPPORTED, FORMAT_GAP, SKIPPED, PASS)


def _worst(reports: list[ProgramReport]) -> tuple[str, str]:
    if not reports:
        return SKIPPED, "no deployable contract"
    statuses = [(_FUZZ_STATUS.get(r.status, CRASH), r) for r in reports]
    status, report = min(statuses, key=lambda item: _SEVERITY.index(item[0]))
    reason = report.reason or (str(report.mismatches[0]) if report.mismatches else "")
    return status, f"{report.contract}: {reason}" if reason else ""


def run_semantic_case(
    corpus: str, path: Path, root: Path, ssa: bool, txs: int, via_ir: bool | None = None
) -> CaseResult:
    report = run_semantic_test(path, ssa=ssa, fuzz_transactions=txs, via_ir=via_ir)
    fuzz = _FUZZ_STATUS.get(report.fuzz, report.fuzz)
    case = path.relative_to(root).as_posix() + _pipeline_suffix(via_ir)
    return CaseResult(corpus, case, report.status, report.reason, fuzz, report.fuzz_reason)


def _pipeline_suffix(via_ir: bool | None) -> str:
    """Cases replayed in a chosen pipeline are named with it, as in `a.sol@legacy`."""
    if via_ir is None:
        return ""
    return "@via-ir" if via_ir else "@legacy"


def run_vyper_case(corpus: str, case: str, source: str, ssa: bool, txs: int) -> CaseResult:
    with tempfile.TemporaryDirectory(prefix="slithir-vyper-") as directory:
        # The contract is named after its file
        path = Path(directory) / "snippet.vy"
        path.write_text(source, encoding="utf-8")
        seed = random.Random(case).randrange(1 << 30)
        reports = run_file(path, "vyper", seed, txs, ssa=ssa)
    status, reason = _worst(reports)
    return CaseResult(corpus, case, status, reason)


def result_json(result: CaseResult) -> dict[str, object]:
    return dict(asdict(result))


# Running a corpus ----------------------------------------------------------------------------


@dataclass(frozen=True)
class RunOptions:
    ssa: bool = True
    # Random transactions per contract (the difffuzz path); 0 replays the expectations only
    transactions: int = 20
    jobs: int = 1
    limit: int | None = None
    # Only the cases whose identifier contains this text
    match: str = ""
    # Directory of the vyper executable to use (a Vyper corpus needs its release)
    vyper_bin: str = ""
    # Seconds after which a case is stopped (some programs loop or allocate without bound)
    timeout: float = 300
    # The solc pipelines semantic tests are replayed in: None is the test's own (see
    # compile_settings), True via-IR, False legacy
    pipelines: tuple[bool | None, ...] = (None,)


# A semantic test and its pipeline, or the source of a Vyper snippet
Case = tuple[str, str | tuple[Path, bool | None]]


def _select(cases: list[Case], options: RunOptions) -> list[Case]:
    chosen = [case for case in cases if options.match in case[0]]
    return chosen[: options.limit] if options.limit is not None else chosen


def _cases(corpus: Corpus, root: Path, options: RunOptions) -> list[Case]:
    cases: list[Case] = []
    if corpus.kind == "vyper":
        cases += vyper_snippets(root)
    else:
        cases += [
            (path.relative_to(root).as_posix() + _pipeline_suffix(via_ir), (path, via_ir))
            for path in semantic_files(root)
            for via_ir in options.pipelines
        ]
    return _select(cases, options)


_Task = tuple[str, Path, str, str | tuple[Path, bool | None], "RunOptions"]


def _run_case(task: _Task) -> CaseResult:
    name, root, case, payload, options = task
    try:
        if isinstance(payload, tuple):
            path, via_ir = payload
            return run_semantic_case(
                name, path, root, options.ssa, options.transactions, via_ir=via_ir
            )
        return run_vyper_case(name, case, payload, options.ssa, options.transactions)
    except Exception as error:  # a fault of the harness itself, kept so the run goes on
        return CaseResult(name, case, CRASH, f"harness: {type(error).__name__}: {error}")


def use_vyper(vyper_bin: str) -> None:
    """Put the vyper executable of the directory `vyper_bin` (if given) first on the PATH."""
    if vyper_bin:
        os.environ["PATH"] = f"{vyper_bin}{os.pathsep}{os.environ.get('PATH', '')}"


def run_corpus(name: str, cache: Path, options: RunOptions) -> Iterator[CaseResult]:
    """Fetch the corpus `name` at its pinned commit and run each of its cases, each in a forked
    process stopped after `options.timeout` seconds (results come in completion order)."""
    corpus = CORPORA[name]
    root = fetch(corpus.repo, cache)
    use_vyper(options.vyper_bin)
    tasks = [
        (name, root, case, payload, options) for case, payload in _cases(corpus, root, options)
    ]
    for task, result, code in forked(_run_case, tasks, options.jobs, options.timeout):
        _, _, case, _, _ = task
        if result is not None:
            yield result
        elif code is None:
            yield CaseResult(name, case, SKIPPED, f"timeout after {options.timeout}s")
        else:
            yield CaseResult(name, case, CRASH, f"harness: the process died (exit code {code})")


# Running cases in forked processes ------------------------------------------------------------


@dataclass
class _Running(Generic[T, R]):
    item: T
    process: "multiprocessing.process.BaseProcess"
    receiver: "Connection"
    deadline: float


def _child(run: Callable[[T], R], item: T, sender: "Connection") -> None:
    sender.send(run(item))
    sender.close()


def _start(run: Callable[[T], R], item: T, timeout: float) -> _Running[T, R]:
    context = multiprocessing.get_context("fork")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_child, args=(run, item, sender), daemon=True)
    process.start()
    sender.close()
    return _Running(item, process, receiver, time.monotonic() + timeout)


def _finish(running: _Running[T, R]) -> tuple[T, R | None, int | None]:
    try:
        if running.receiver.poll():
            return running.item, cast("R", running.receiver.recv()), None
    except EOFError:
        pass
    finally:
        running.process.kill()
        running.process.join()
        running.receiver.close()
    if time.monotonic() >= running.deadline:
        return running.item, None, None
    return running.item, None, running.process.exitcode


def _wait_any(running: list[_Running[T, R]]) -> _Running[T, R]:
    """The first item to finish or to reach its deadline."""
    while True:
        now = time.monotonic()
        for item in running:
            if item.receiver.poll() or not item.process.is_alive() or now >= item.deadline:
                return item
        timeout = min(item.deadline for item in running) - now
        wait([item.receiver for item in running], timeout=max(timeout, 0.01))


def forked(
    run: Callable[[T], R], items: list[T], jobs: int, timeout: float
) -> Iterator[tuple[T, R | None, int | None]]:
    """Run `run` on each item, `jobs` at a time, each in a forked process stopped after `timeout`
    seconds. Yields each item with its result in completion order; without a result, with the
    exit code of the process, or None when it timed out."""
    pending = list(reversed(items))
    running: list[_Running[T, R]] = []
    while pending or running:
        while pending and len(running) < max(jobs, 1):
            running.append(_start(run, pending.pop(), timeout))
        finished = _wait_any(running)
        running.remove(finished)
        yield _finish(finished)
