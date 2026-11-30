"""The interpreter must agree with solc bytecode run in revm (pyrevm).

Set SLITHIR_FUZZ_SEEDS to fuzz with more generated programs per compiler version.
"""

import os
import re
from pathlib import Path

import pytest

from slither.slithir.interpreter.difffuzz.fuzz import compile_file, run_file, run_generated
from slither.slithir.interpreter.difffuzz.generator import GeneratorOptions
from slither.slithir.utils.ssa_verifier import verify_function_ssa


pytest.importorskip("pyrevm")

SEEDS = int(os.environ.get("SLITHIR_FUZZ_SEEDS", "3"))
TEST_DATA = Path(__file__).resolve().parent.parent / "test_data"


# SlithIR follows the pipeline of the unit; via-IR exists from 0.8.13, so older versions are
# compared against legacy bytecode.
_GENERATED = [("0.8.28", True), ("0.8.28", False), ("0.7.6", False), ("0.6.12", False)]


@pytest.mark.parametrize(("version", "via_ir"), _GENERATED)
@pytest.mark.parametrize("seed", range(SEEDS))
def test_generated_program_matches_evm(
    seed: int, version: str, via_ir: bool, solc_binary_path
) -> None:
    solc_binary_path(version)
    report, source = run_generated(seed, version, transactions=12, via_ir=via_ir)
    assert report.status == "ok", f"{report}\n{source}"


# The SSA form must agree with the EVM too, on programs whose control flow and aliasing stress it
@pytest.mark.parametrize(("version", "via_ir"), _GENERATED[:3])
@pytest.mark.parametrize("seed", range(SEEDS))
def test_generated_program_matches_evm_in_ssa_mode(
    seed: int, version: str, via_ir: bool, solc_binary_path
) -> None:
    solc_binary_path(version)
    options = GeneratorOptions(ssa_stress=True)
    report, source = run_generated(
        seed, version, transactions=12, options=options, via_ir=via_ir, ssa=True
    )
    assert report.status == "ok", f"{report}\n{source}"


def test_semantics_corpus_matches_evm_in_ssa_mode(solc_binary_path) -> None:
    solc_binary_path("0.8.28")
    path = TEST_DATA / "semantics.sol"
    reports = run_file(path, "0.8.28", seed=7, transactions=60, via_ir=True, ssa=True)
    assert [r.status for r in reports] == ["ok", "ok"], reports


def test_semantics_corpus_matches_evm(solc_binary_path) -> None:
    solc_binary_path("0.8.28")
    reports = run_file(TEST_DATA / "semantics.sol", "0.8.28", seed=7, transactions=60, via_ir=True)
    assert {r.contract for r in reports} == {"Counter", "Semantics"}
    for report in reports:
        assert report.status == "ok", report
        assert report.transactions == 60


def test_short_circuit_matches_evm(solc_binary_path) -> None:
    solc_binary_path("0.8.28")
    reports = run_file(TEST_DATA / "short_circuit.sol", "0.8.28", seed=3, transactions=40)
    assert [r.status for r in reports] == ["ok"], reports


@pytest.mark.parametrize(("version", "via_ir"), [("0.8.28", True), ("0.7.6", False)])
def test_ir_gaps_match_evm(version: str, via_ir: bool, solc_binary_path) -> None:
    """Calldata slices, anonymous events, function pointers, constant members and base
    constructor arguments given in inheritance lists."""
    solc_binary_path(version)
    reports = run_file(TEST_DATA / "ir_gaps.sol", version, seed=5, transactions=60, via_ir=via_ir)
    assert len(reports) == 8
    for report in reports:
        assert report.status == "ok", report


def test_ir_gaps_match_evm_in_ssa_mode(solc_binary_path) -> None:
    solc_binary_path("0.8.28")
    path = TEST_DATA / "ir_gaps.sol"
    reports = run_file(path, "0.8.28", seed=5, transactions=60, via_ir=True, ssa=True)
    assert len(reports) == 8
    for report in reports:
        assert report.status == "ok", report


@pytest.mark.parametrize("ssa", [False, True])
@pytest.mark.parametrize(("version", "via_ir"), [("0.8.28", True), ("0.6.12", False)])
def test_constructors_match_evm(version: str, via_ir: bool, ssa: bool, solc_binary_path) -> None:
    """Base constructor calls over several nodes, resumed in the constructor's own frame."""
    solc_binary_path(version)
    path = TEST_DATA / "constructors.sol"
    reports = run_file(path, version, seed=3, transactions=30, via_ir=via_ir, ssa=ssa)
    assert {r.contract for r in reports} == {"Plain", "Small", "Guarded", "Outer"}
    for report in reports:
        assert report.status == "ok", report


@pytest.mark.parametrize("ssa", [False, True], ids=["ir", "ssa"])
def test_ssa_control_flow_matches_evm(ssa: bool, solc_binary_path) -> None:
    """Placeholders in loops, nested try/catch, break/continue/return in nested loops and
    critical edges (from solc's semanticTests)."""
    solc_binary_path("0.8.28")
    path = TEST_DATA / "ssa_control_flow.sol"
    reports = run_file(path, "0.8.28", seed=11, transactions=60, via_ir=True, ssa=ssa)
    assert {r.contract for r in reports} == {"Modifiers", "Tries", "Loops"}
    for report in reports:
        assert report.status == "ok", report


@pytest.mark.parametrize("name", ["ssa_control_flow.sol", "ssa_yul_control_flow.sol"])
def test_ssa_control_flow_is_well_formed(name: str, solc_binary_path) -> None:
    """Yul for/break/continue/leave/switch included"""
    solc_binary_path("0.8.28")
    slither = compile_file(TEST_DATA / name, "0.8.28", via_ir=True)
    assert not isinstance(slither, str), slither
    violations = [
        violation
        for unit in slither.compilation_units
        for function in unit.functions_and_modifiers
        for violation in verify_function_ssa(function)
    ]
    assert violations == []


# A divergence that another component must fix is expected to fail: its program states
# "xfail: <component and reason>" on a comment line
_XFAIL = re.compile(r"^(?://|#) xfail: (.+)$", re.MULTILINE)


def _divergences() -> list[object]:
    """Each Solidity program in both solc pipelines, each Vyper program once."""
    params: list[object] = []
    for path in sorted((TEST_DATA / "divergences").glob("*.[sv][oy]*")):
        xfail = _XFAIL.search(path.read_text())
        marks = [pytest.mark.xfail(strict=True, reason=xfail.group(1))] if xfail else []
        pipelines = [True] if path.suffix == ".vy" else [True, False]
        for via_ir in pipelines:
            name = path.name if path.suffix == ".vy" else f"{path.name}-{_pipeline(via_ir)}"
            params.append(pytest.param(path, via_ir, id=name, marks=marks))
    return params


def _pipeline(via_ir: bool) -> str:
    return "via-ir" if via_ir else "legacy"


# A Vyper program for Vyper 0.5 runs with the compiler that SLITHER_TEST_VYPER_05 names
_VYPER_05 = re.compile(r"^# pragma version >=0\.5", re.MULTILINE)


def _use_vyper_05(monkeypatch: pytest.MonkeyPatch) -> None:
    vyper = os.environ.get("SLITHER_TEST_VYPER_05")
    if not vyper:
        pytest.skip("needs Vyper >= 0.5 (set SLITHER_TEST_VYPER_05 to its executable)")
    monkeypatch.setenv("PATH", f"{Path(vyper).parent}{os.pathsep}{os.environ['PATH']}")


# Programs on which the interpreter once disagreed with the EVM, one per root cause
@pytest.mark.parametrize(("path", "via_ir"), _divergences())
@pytest.mark.parametrize("ssa", [False, True], ids=["ir", "ssa"])
def test_divergence_matches_evm(
    path: Path, via_ir: bool, ssa: bool, solc_binary_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    version = "vyper" if path.suffix == ".vy" else "0.8.28"
    if path.suffix == ".sol":
        solc_binary_path(version)
    if _VYPER_05.search(path.read_text()):
        _use_vyper_05(monkeypatch)
    reports = run_file(path, version, seed=3, transactions=40, via_ir=via_ir, ssa=ssa)
    assert reports, path
    for report in reports:
        assert report.status == "ok", report


@pytest.mark.parametrize("ssa", [False, True], ids=["ir", "ssa"])
def test_solc_0_4_callable_values_match_evm(ssa: bool, solc_binary_path) -> None:
    """Events and contract creation functions stored in `var` locals, then called."""
    solc_binary_path("0.4.26")
    path = TEST_DATA / "solc_0_4" / "callable_values.sol"
    reports = run_file(path, "0.4.26", seed=3, transactions=30, via_ir=False, ssa=ssa)
    assert {r.contract for r in reports} == {"Child", "CallableValues"}
    for report in reports:
        assert report.status == "ok", report


@pytest.mark.parametrize("version", ["0.4.26", "0.6.12"])
@pytest.mark.parametrize("ssa", [False, True], ids=["ir", "ssa"])
def test_legacy_call_options_match_evm(version: str, ssa: bool, solc_binary_path) -> None:
    """`.value()` and `.gas()` options, and functions named value or gas."""
    solc_binary_path(version)
    path = TEST_DATA / "solc_0_4" / "legacy_call_options.sol"
    reports = run_file(path, version, seed=3, transactions=40, via_ir=False, ssa=ssa)
    assert "LegacyCallOptions" in {r.contract for r in reports}
    for report in reports:
        assert report.status == "ok", report


EVALUATION_ORDER = TEST_DATA / "evaluation_order"
_LEGACY_ONLY = [("0.8.28", False), ("0.6.12", False), ("0.4.26", False)]
# Probes of what solc's pipelines do differently (see slither/visitors/slithir/evaluation_order.py
# and Interpreter.construct, restart_body): each public function runs once, against the bytecode
# of each pipeline. codegen_internals.sol (inline assembly) and libraries.sol (linked libraries)
# are probes of the EVM only.
_EVALUATION_ORDER_CASES = [
    *[
        (name, version, via_ir)
        for name in ("expressions.sol", "modifiers.sol", "state_initialization.sol", "deletes.sol")
        for version, via_ir in [("0.8.28", True), *_LEGACY_ONLY]
    ],
    *[
        (name, "0.8.28", via_ir)
        for name in ("expressions_0_8.sol", "user_operators.sol")
        for via_ir in (True, False)
    ],
    ("allocation.sol", "0.8.28", True),
    *[("declarations.sol", version, False) for version in ("0.4.26", "0.5.17", "0.8.28")],
    # solc 0.8.37 fixed `delete` of a bytes element in legacy code
    ("deletes.sol", "0.8.39", False),
]


@pytest.mark.parametrize(
    ("name", "version", "via_ir"),
    [
        pytest.param(*case, id=f"{case[0]}-{case[1]}-{_pipeline(case[2])}")
        for case in _EVALUATION_ORDER_CASES
    ],
)
@pytest.mark.parametrize("ssa", [False, True], ids=["ir", "ssa"])
def test_evaluation_order_matches_evm(
    name: str, version: str, via_ir: bool, ssa: bool, solc_binary_path
) -> None:
    solc_binary_path(version)
    path = EVALUATION_ORDER / name
    reports = run_file(path, version, 1, 3, via_ir=via_ir, ssa=ssa, every=True)
    assert reports, path
    for report in reports:
        assert report.status == "ok", report


# The programs are shared with the IR snapshots (tests/unit/slithir/test_data/ir)
CONTROL_FLOW = TEST_DATA.parent.parent / "test_data" / "ir"


# Conditionals and short-circuiting operators in every statement context, with operands that
# have side effects or revert: the right operand of && and ||, and the branch not taken, must not
# run (see slither/utils/control_flow_lowering.py)
@pytest.mark.parametrize("ssa", [False, True], ids=["ir", "ssa"])
@pytest.mark.parametrize("via_ir", [True, False], ids=["via-ir", "legacy"])
def test_control_flow_matches_evm(via_ir: bool, ssa: bool, solc_binary_path) -> None:
    solc_binary_path("0.8.28")
    path = CONTROL_FLOW / "control_flow_contexts.sol"
    reports = run_file(path, "0.8.28", 4, 150, via_ir=via_ir, ssa=ssa, every=True)
    assert [r.contract for r in reports] == ["ShortCircuits"], reports
    assert reports[0].status == "ok", reports[0]


@pytest.mark.parametrize("ssa", [False, True], ids=["ir", "ssa"])
def test_vyper_control_flow_matches_evm(ssa: bool) -> None:
    path = CONTROL_FLOW / "control_flow_contexts.vy"
    reports = run_file(path, "vyper", 4, 150, ssa=ssa, every=True)
    assert [r.status for r in reports] == ["ok"], reports
