"""Data dependency must report every explicit flow the interpreter observes.

Set SLITHIR_FUZZ_SEEDS to check more generated programs per compiler version.
"""

import os
from pathlib import Path

import pytest

from slither.analyses.data_dependency import context_sensitive
from slither.analyses.dataflow.dependency_transfer import FunctionDependency
from slither.slithir.interpreter.difffuzz.fuzz import generated_program
from slither.slithir.interpreter.difffuzz.generator import GeneratorOptions
from slither.slithir.interpreter.difffuzz.oracle import OracleReport, check_file, check_source
from slither.slithir.interpreter.difffuzz.taint_oracle import TaintOracle

SEEDS = int(os.environ.get("SLITHIR_FUZZ_SEEDS", "3"))
OPTIONS = GeneratorOptions(ssa_stress=True)
DATA = Path(__file__).resolve().parent.parent / "test_data"
FLOWS = DATA / "taint_flows.sol"


def _violations(reports: list[OracleReport]) -> str:
    return "\n".join(str(v) for report in reports for v in report.violations)


@pytest.mark.parametrize("version", ["0.8.28", "0.6.12"])
@pytest.mark.parametrize("seed", range(1, SEEDS + 1))
def test_generated_programs_are_covered(seed: int, version: str, solc_binary_path) -> None:
    solc_binary_path(version)
    source = generated_program(seed, version, OPTIONS)
    reports = check_source(TaintOracle, source, f"fuzz_{seed}.sol", version, seed, 25)
    reports = [report for report in reports if report.contract == "Fuzz"]
    assert reports
    assert not _violations(reports)
    assert all(report.checked > 0 for report in reports)


def test_flows_are_covered(solc_binary_path) -> None:
    solc_binary_path("0.8.28")
    reports = check_file(TaintOracle, FLOWS, "0.8.28", seed=3, transactions=80)
    assert [report.contract for report in reports] == ["Flows"]
    assert not _violations(reports)
    flows = next(report for report in reports if report.contract == "Flows")
    assert flows.checked > 100
    assert flows.metrics["reported"] >= flows.metrics["unobserved"] > 0


GAPS = {
    "FunctionPointer": "slither/analyses/dataflow/dependency.py: calls through internal "
    "function pointers (InternalDynamicCall) bind no callee, so its variables miss its "
    "callers' arguments",
    "Operators": "slither/analyses/data_dependency: the library and free functions of a "
    "user-defined value type (operators, attached functions) miss their callers' arguments "
    "in the library's context, and the operator's nodes are attributed to another function",
}


@pytest.mark.parametrize(
    "contract",
    [
        pytest.param(name, marks=pytest.mark.xfail(strict=True, raises=AssertionError, reason=r))
        for name, r in GAPS.items()
    ],
)
def test_known_gaps(contract: str, solc_binary_path) -> None:
    solc_binary_path("0.8.28")
    reports = check_file(TaintOracle, DATA / "taint_gaps.sol", "0.8.28", seed=1, transactions=30)
    chosen = [report for report in reports if report.contract == contract]
    assert chosen
    assert not _violations(chosen)


def test_oracle_reports_dropped_operands(solc_binary_path, monkeypatch) -> None:
    """An analysis keeping only the first operand of each operation misses flows."""
    solc_binary_path("0.8.28")
    read_all = FunctionDependency.read_all

    def first_only(self, reads, work):
        return read_all(self, list(reads)[:1], work)

    monkeypatch.setattr(FunctionDependency, "read_all", first_only)
    reports = check_file(TaintOracle, FLOWS, "0.8.28", seed=3, transactions=20)
    assert "function context" in _violations(reports)


def test_oracle_reports_lost_storage_flows(solc_binary_path, monkeypatch) -> None:
    """An analysis forgetting what other transactions wrote misses inter-transaction flows."""
    solc_binary_path("0.8.28")
    monkeypatch.setattr(context_sensitive._StorageResolver, "_storage_writes", lambda _: {})
    reports = check_file(TaintOracle, FLOWS, "0.8.28", seed=3, transactions=40)
    assert "contract context" in _violations(reports)
