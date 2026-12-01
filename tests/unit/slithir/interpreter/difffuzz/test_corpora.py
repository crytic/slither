"""Semantic tests (solc's isoltest format) replayed through the interpreter and revm.

The files under test_data/semantic are written for Slither. The external corpora (solc's
semantic tests, Vyper's functional tests, evm-corpus) are fetched at pinned commits and run only
when SLITHIR_CORPORA names them, e.g. SLITHIR_CORPORA=solidity,vyper-0.4.3; a run fails on a
divergence or a crash, and the other categories are summarised.
"""

import os
import re
from collections import Counter
from pathlib import Path

import pytest

from slither.slithir.interpreter.difffuzz.corpora import (
    CORPORA,
    RunOptions,
    cache_directory,
    run_corpus,
    semantic_files,
    vyper_snippets,
)
from slither.slithir.interpreter.difffuzz.semantic import (
    CRASH,
    DIVERGENCE,
    PASS,
    SKIPPED,
    SOLC_VERSION,
    run_semantic_test,
)

pytest.importorskip("pyrevm")

SEMANTIC = Path(__file__).resolve().parent.parent / "test_data" / "semantic"
SELECTED = [name for name in os.environ.get("SLITHIR_CORPORA", "").split(",") if name]


def test_corpus_cases(tmp_path: Path) -> None:
    (tmp_path / "_support").mkdir()
    (tmp_path / "_support" / "lib.sol").write_text("contract L {}")
    (tmp_path / "a.sol").write_text("contract A {}\n// ----\n// f() ->\n")
    (tmp_path / "._a.sol").write_bytes(b"\x00\x05\x16\x07")
    assert semantic_files(tmp_path) == [tmp_path / "a.sol"]
    (tmp_path / "test_x.py").write_text(
        'code = """\n@external\ndef f() -> uint256:\n    return 1\n"""\n'
        'templated = f"""\n@external\ndef g() -> {1}:\n    pass\n"""\n'
        'other = "not a contract"\n'
    )
    assert [case for case, _ in vyper_snippets(tmp_path)] == ["test_x:1"]


# A test that another component must fix states "xfail: <component and reason>" on a line
_XFAIL = re.compile(r"^// xfail: (.+)$", re.MULTILINE)


def _semantic_tests() -> list[object]:
    """Each test in both solc pipelines."""
    params: list[object] = []
    for path in sorted(SEMANTIC.glob("*.sol")):
        xfail = _XFAIL.search(path.read_text())
        marks = [pytest.mark.xfail(strict=True, reason=xfail.group(1))] if xfail else []
        for via_ir in (True, False):
            name = f"{path.stem}-{'via-ir' if via_ir else 'legacy'}"
            params.append(pytest.param(path, via_ir, id=name, marks=marks))
    return params


@pytest.mark.parametrize(("path", "via_ir"), _semantic_tests())
def test_semantic_test_passes(path: Path, via_ir: bool, solc_binary_path) -> None:
    solc_binary_path(SOLC_VERSION)
    report = run_semantic_test(path, ssa=True, fuzz_transactions=10, via_ir=via_ir)
    if report.status == SKIPPED and report.reason.startswith("the test runs only"):
        pytest.skip(report.reason)
    assert report.status == PASS, report
    assert report.fuzz in ("ok", "skipped"), report


@pytest.mark.skipif(not SELECTED, reason="set SLITHIR_CORPORA to run the external corpora")
@pytest.mark.parametrize("name", SELECTED)
def test_external_corpus(name: str, solc_binary_path) -> None:
    assert name in CORPORA, f"unknown corpus {name}; choose from {sorted(CORPORA)}"
    if CORPORA[name].kind == "semantic":
        solc_binary_path(SOLC_VERSION)
    jobs = int(os.environ.get("SLITHIR_CORPORA_JOBS", "2"))
    options = RunOptions(jobs=jobs, vyper_bin=os.environ.get("SLITHIR_VYPER_BIN", ""))
    statuses: Counter[str] = Counter()
    failures: list[str] = []
    for result in run_corpus(name, cache_directory(), options):
        statuses[result.status] += 1
        if result.status in (DIVERGENCE, CRASH) or result.fuzz in (DIVERGENCE, CRASH):
            failures.append(f"{result.case}: {result.reason} {result.fuzz_reason}")
    print(dict(statuses))
    assert not failures, "\n".join(failures)
