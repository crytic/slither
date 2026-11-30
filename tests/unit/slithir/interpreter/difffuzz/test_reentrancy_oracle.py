"""Every state inconsistency a reentrant attacker causes must be a reported hazard.

Set SLITHIR_FUZZ_SEEDS to check more generated programs.
"""

import os
from pathlib import Path

import pytest

from slither.analyses.reentrancy import hazards
from slither.slithir.interpreter.difffuzz.fuzz import generated_program
from slither.slithir.interpreter.difffuzz.generator import GeneratorOptions
from slither.slithir.interpreter.difffuzz.oracle import OracleReport, check_file, check_source
from slither.slithir.interpreter.difffuzz.reentrancy_oracle import ReentrancyOracle

SEEDS = int(os.environ.get("SLITHIR_FUZZ_SEEDS", "3"))
OPTIONS = GeneratorOptions(reentrancy=True)
DATA = Path(__file__).resolve().parent.parent / "test_data"
HAZARDS = Path(__file__).resolve().parents[3] / "analyses" / "ui" / "reentrancy" / "hazards.sol"


def _violations(reports: list[OracleReport]) -> str:
    return "\n".join(str(v) for report in reports for v in report.violations)


def _gap_reports(contract: str) -> list[OracleReport]:
    reports = check_file(ReentrancyOracle, DATA / "reentrancy_gaps.sol", "0.8.28", 1, 60)
    return [report for report in reports if report.contract == contract]


@pytest.mark.parametrize("seed", range(1, SEEDS + 1))
def test_generated_programs_are_covered(seed: int, solc_binary_path) -> None:
    solc_binary_path("0.8.28")
    source = generated_program(seed, "0.8.28", OPTIONS)
    reports = check_source(ReentrancyOracle, source, f"fuzz_{seed}.sol", "0.8.28", seed, 40)
    reports = [report for report in reports if report.contract == "Fuzz"]
    assert reports
    assert not _violations(reports)


def test_annotated_hazards_are_covered(solc_binary_path) -> None:
    """The contracts of the analysis' annotation tests, attacked at random."""
    solc_binary_path("0.8.28")
    reports = check_file(ReentrancyOracle, HAZARDS, "0.8.28", seed=1, transactions=40)
    assert not _violations(reports)
    assert sum(report.checked for report in reports) > 0


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="slither/analyses/reentrancy/hazards.py: a write after the call computed from a "
    "value read before it is classified benign (_writes_after classifies by path only)",
)
def test_stale_derived_write(solc_binary_path) -> None:
    solc_binary_path("0.8.28")
    assert not _violations(_gap_reports("StaleDerivedWrite"))


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="slither/analyses/reentrancy/hazards.py: a read after the call feeding a later call "
    "in another node is no destructive read (feeds_call is per node)",
)
def test_destructive_read_in_another_node(solc_binary_path) -> None:
    solc_binary_path("0.8.28")
    assert not _violations(_gap_reports("SeparateNodeRead"))


def test_oracle_reports_missing_hazards(solc_binary_path, monkeypatch) -> None:
    """With no hazard reported, the inconsistencies of a classic reentrancy are violations."""
    solc_binary_path("0.8.28")
    monkeypatch.setattr(hazards.ContractReentrancy, "analyze", lambda self, function: [])
    reports = check_file(ReentrancyOracle, HAZARDS, "0.8.28", seed=1, transactions=40)
    assert "inconsistent" in _violations(reports)
