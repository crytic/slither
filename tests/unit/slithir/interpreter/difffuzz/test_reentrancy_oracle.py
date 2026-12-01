"""Every state inconsistency a reentrant attacker causes must be a reported hazard.

Set SLITHIR_FUZZ_SEEDS to check more generated programs.
"""

import os
from pathlib import Path

import pytest

from slither.analyses.reentrancy import hazards
from slither.slithir.interpreter.difffuzz.fuzz import generated_program
from slither.slithir.interpreter.difffuzz.generator import GeneratorOptions
from slither.slithir.interpreter.difffuzz.oracle import (
    OracleReport,
    check_file,
    check_source,
    deployed_programs,
)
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


def test_generated_programs_are_covered(solc_binary_path) -> None:
    """The first SEEDS generated programs that deploy (and those before them, whose constructor
    reverts), with inline assembly and transient storage."""
    solc_binary_path("0.8.28")
    reports = list(deployed_programs(ReentrancyOracle, "0.8.28", OPTIONS, SEEDS, 40))
    assert not _violations(reports)


def test_annotated_hazards_are_covered(solc_binary_path) -> None:
    """The contracts of the analysis' annotation tests, attacked at random."""
    solc_binary_path("0.8.28")
    reports = check_file(ReentrancyOracle, HAZARDS, "0.8.28", seed=1, transactions=40)
    assert not _violations(reports)
    assert sum(report.checked for report in reports) > 0


def test_stale_derived_write(solc_binary_path) -> None:
    """A write after the call computed from a value loaded before it (load provenance)."""
    solc_binary_path("0.8.28")
    assert not _violations(_gap_reports("StaleDerivedWrite"))


def test_destructive_read_in_another_node(solc_binary_path) -> None:
    """A load after the call feeding a later call through a local variable."""
    solc_binary_path("0.8.28")
    assert not _violations(_gap_reports("SeparateNodeRead"))


def test_balance_derived_write(solc_binary_path) -> None:
    """A write after the call computed from address(this).balance, which deposit changes."""
    solc_binary_path("0.8.28")
    assert not _violations(_gap_reports("BalanceDerivedWrite"))


def test_write_after_sending_from_the_balance(solc_binary_path) -> None:
    """A reentry paying from the balance that the call lowered, and writing what the
    function writes after the call."""
    solc_binary_path("0.8.28")
    assert not _violations(_gap_reports("PendingBalance"))


def test_oracle_reports_missing_hazards(solc_binary_path, monkeypatch) -> None:
    """With no hazard reported, the inconsistencies of a classic reentrancy are violations."""
    solc_binary_path("0.8.28")
    monkeypatch.setattr(hazards.ContractReentrancy, "analyze", lambda self, function: [])
    reports = check_file(ReentrancyOracle, HAZARDS, "0.8.28", seed=1, transactions=40)
    assert "inconsistent" in _violations(reports)
