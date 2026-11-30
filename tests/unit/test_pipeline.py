"""The passes of slither.pipeline: order, verification, failures, laziness of the analyses."""

from pathlib import Path

import pytest
from crytic_compile.utils.zip import load_from_zip

from slither import Slither
from slither.analyses.data_dependency.data_dependency import DATA_DEPENDENCY
from slither.analyses.storage_pointer import STORAGE_POINTERS
from slither.detectors.attributes.constant_pragma import ConstantPragma
from slither.exceptions import SlitherException
from slither.pipeline import (
    IR_TEXT_PIPELINE,
    SOLIDITY_PIPELINE,
    VYPER_PIPELINE,
    Pass,
    run_pipeline,
)

E2E = Path(__file__).resolve().parents[1] / "e2e"
REENTRANCY = E2E / "detectors/test_data/reentrancy-eth/0.8.10/non_reentrant_modifier.sol-0.8.10.zip"


def test_pass_order() -> None:
    assert [p.name for p in SOLIDITY_PIPELINE] == [
        "typed-ast",
        "declarations",
        "resolution",
        "bodies",
        "cfg",
        "ir",
        "ssa",
        "ssa-link",
    ]
    assert [p.name for p in IR_TEXT_PIPELINE][-2:] == ["ssa", "ssa-link"]


@pytest.mark.parametrize("step", [*SOLIDITY_PIPELINE, *VYPER_PIPELINE, *IR_TEXT_PIPELINE])
def test_passes_are_described(step: Pass[object]) -> None:
    assert step.inputs and step.outputs and step.description


def _recording(name: str, log: list[str], fail_on: object = None) -> Pass[object]:
    def run(frontend: object) -> None:
        """Record the frontend"""
        if frontend is fail_on:
            raise ValueError(name)
        log.append(f"{name}:{frontend}")

    return Pass(name, "in", "out", run)


def test_each_pass_runs_on_every_frontend_first() -> None:
    log: list[str] = []
    run_pipeline([_recording("a", log), _recording("b", log)], ["x", "y"])
    assert log == ["a:x", "a:y", "b:x", "b:y"]


def test_stop_before() -> None:
    log: list[str] = []
    run_pipeline([_recording("a", log), _recording("b", log)], ["x"], stop_before="b")
    assert log == ["a:x"]


def test_no_fail_drops_the_failing_frontend() -> None:
    log: list[str] = []
    passes = [_recording("a", log, fail_on="x"), _recording("b", log)]
    run_pipeline(passes, ["x", "y"], no_fail=True)
    assert log == ["a:y", "b:y"]
    with pytest.raises(ValueError):
        run_pipeline(passes, ["x", "y"])


def test_verification_failure_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def run(_frontend: object) -> None:
        """Do nothing"""

    broken = Pass("broken", "in", "out", run, verify=lambda _f: ["bad"])
    monkeypatch.delenv("SLITHER_VERIFY_IR", raising=False)
    run_pipeline([broken], ["x"])
    with pytest.raises(SlitherException, match="after the pass broken:\nbad"):
        run_pipeline([broken], ["x"], verify=True)
    monkeypatch.setenv("SLITHER_VERIFY_IR", "1")
    with pytest.raises(SlitherException):
        run_pipeline([broken], ["x"])


def test_a_pass_needs_a_docstring() -> None:
    with pytest.raises(SlitherException, match="docstring"):
        Pass("undocumented", "in", "out", lambda _f: None)


def test_cheap_detector_computes_no_analysis() -> None:
    slither = Slither(load_from_zip(str(REENTRANCY))[0])
    slither.register_detector(ConstantPragma)
    slither.run_detectors()
    for unit in slither.compilation_units:
        assert not unit.analyses.is_cached(DATA_DEPENDENCY)
        assert not unit.analyses.is_cached(STORAGE_POINTERS)
