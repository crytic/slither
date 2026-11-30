"""The value-set analysis must cover every value and every point the interpreter reaches.

Set SLITHIR_FUZZ_SEEDS to check more generated programs per compiler version.
"""

import os
from pathlib import Path

import pytest

from slither.analyses.dataflow import value_transfer
from slither.analyses.dataflow.values import AbstractValue
from slither.slithir.interpreter.difffuzz.fuzz import generated_program
from slither.slithir.interpreter.difffuzz.generator import GeneratorOptions
from slither.slithir.interpreter.difffuzz.oracle import (
    OracleReport,
    check_file,
    check_source,
    deployed_programs,
)
from slither.slithir.interpreter.difffuzz.value_oracle import ValueOracle

SEEDS = int(os.environ.get("SLITHIR_FUZZ_SEEDS", "3"))
OPTIONS = GeneratorOptions(ssa_stress=True)
ANNOTATED = Path(__file__).resolve().parents[3] / "analyses" / "ui" / "value_analysis"


def _violations(reports: list[OracleReport]) -> str:
    return "\n".join(str(v) for report in reports for v in report.violations)


@pytest.mark.parametrize("version", ["0.8.28", "0.6.12"])
def test_generated_programs_are_covered(version: str, solc_binary_path) -> None:
    """The first SEEDS generated programs that deploy (and those before them, whose constructor
    reverts), with inline assembly and transient storage."""
    solc_binary_path(version)
    reports = list(deployed_programs(ValueOracle, version, OPTIONS, SEEDS, 25))
    assert not _violations(reports)
    assert all(report.checked > 0 for report in reports if report.deployed)
    assert sum(report.metrics["constant"] for report in reports) > 0


@pytest.mark.parametrize("name", ["loops.sol", "refinement.sol", "checked_overflow.sol"])
def test_annotated_programs_are_covered(name: str, solc_binary_path) -> None:
    """The programs of the value analysis' annotation tests, run with random arguments."""
    solc_binary_path("0.8.28")
    reports = check_file(ValueOracle, ANNOTATED / name, "0.8.28", seed=1, transactions=40)
    assert reports
    assert not _violations(reports)


def test_assembly_words_are_covered(solc_binary_path) -> None:
    solc_binary_path("0.8.28")
    path = Path(__file__).resolve().parent.parent / "test_data" / "value_assembly.sol"
    reports = check_file(ValueOracle, path, "0.8.28", seed=1, transactions=30)
    assert reports
    assert not _violations(reports)
    assert all(report.checked > 0 for report in reports)


def test_oracle_reports_an_unsound_join(solc_binary_path, monkeypatch) -> None:
    """A join that keeps one side loses the values of the other path."""
    solc_binary_path("0.8.28")
    monkeypatch.setattr(AbstractValue, "join", lambda self, other: self)
    reports = check_file(ValueOracle, ANNOTATED / "loops.sol", "0.8.28", seed=1, transactions=5)
    assert "holds" in _violations(reports)


def test_oracle_reports_a_wrongly_dead_branch(solc_binary_path, monkeypatch) -> None:
    """An analysis pruning every else branch finds executed code unreachable."""
    solc_binary_path("0.8.28")
    refine = value_transfer.FunctionValues._refine_branch

    def prune_else(self, source, target, state):
        if source.son_false is target and source.son_true is not target:
            return None
        return refine(self, source, target, state)

    monkeypatch.setattr(value_transfer.FunctionValues, "_refine_branch", prune_else)
    reports = check_file(ValueOracle, ANNOTATED / "loops.sol", "0.8.28", seed=1, transactions=5)
    assert "unreachable" in _violations(reports)
