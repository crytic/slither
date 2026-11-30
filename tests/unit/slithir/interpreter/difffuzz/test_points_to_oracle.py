"""The points-to analysis must cover every location the interpreter reaches.

Set SLITHIR_FUZZ_SEEDS to check more generated programs per compiler version.
"""

import os
import tempfile
from pathlib import Path

import pytest

import slither.slithir.interpreter.difffuzz.points_to_oracle as oracle
from slither.slithir.interpreter.difffuzz.fuzz import generated_program
from slither.slithir.interpreter.difffuzz.generator import GeneratorOptions
from slither.slithir.interpreter.difffuzz.points_to_oracle import check_file

SEEDS = int(os.environ.get("SLITHIR_FUZZ_SEEDS", "3"))
CORPUS = Path(__file__).resolve().parent.parent / "test_data" / "storage_pointers.sol"
# The storage pointer statements, without the branching arguments and initializers
OPTIONS = GeneratorOptions(ssa_stress=True, storage_pointers=True, expression_control_flow=False)


@pytest.mark.parametrize("version", ["0.8.28", "0.6.12"])
@pytest.mark.parametrize("seed", range(SEEDS))
def test_generated_programs_are_covered(seed: int, version: str, solc_binary_path) -> None:
    solc_binary_path(version)
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / f"fuzz_{seed}.sol"
        path.write_text(generated_program(seed, version, OPTIONS))
        reports = check_file(path, version, seed, transactions=25)
    assert reports
    for report in reports:
        assert not report.violations, "\n".join(str(v) for v in report.violations)
        assert report.checked > 0


def test_pointer_corpus_is_covered(solc_binary_path) -> None:
    """Edge cases after solc's semantic tests and Slither issues on aliasing."""
    solc_binary_path("0.8.28")
    reports = check_file(CORPUS, "0.8.28", seed=5, transactions=80)
    assert {r.contract for r in reports} == {"Pointers", "Libraries"}
    for report in reports:
        assert not report.errors, report.errors
        assert not report.violations, "\n".join(str(v) for v in report.violations)
        assert report.checked > 100


def test_bytes_literal_keys_are_covered() -> None:
    reports = check_file(CORPUS.parent / "bytes_keys.vy", "vyper", seed=5, transactions=20)
    assert reports
    for report in reports:
        assert not report.violations, "\n".join(str(v) for v in report.violations)
        assert report.checked > 0


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="slither/analyses/storage_pointer: the storage reference returned by a call in a "
    "state variable initializer (slitherConstructorVariables) points nowhere",
)
def test_initializer_call_results_are_covered(solc_binary_path) -> None:
    solc_binary_path("0.8.28")
    path = CORPUS.parent / "storage_pointer_initializer.sol"
    reports = check_file(path, "0.8.28", seed=5, transactions=5)
    assert not [v for report in reports for v in report.violations]


@pytest.mark.parametrize(
    ("query", "empty"),
    [("points_to_paths", lambda function, variable: frozenset()), ("may_alias", lambda *_: False)],
    ids=["storage", "memory"],
)
def test_oracle_reports_missed_locations(query, empty, solc_binary_path, monkeypatch) -> None:
    """With an empty analysis, the references the run defines are violations."""
    solc_binary_path("0.8.28")
    monkeypatch.setattr(oracle, query, empty)
    reports = check_file(CORPUS, "0.8.28", seed=5, transactions=20)
    assert any(report.violations for report in reports)
