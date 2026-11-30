"""Traversal scopes: the shared traversal gives each detector the results of its own."""

import inspect
from pathlib import Path

import pytest
from crytic_compile.utils.zip import load_from_zip

from slither import Slither
from slither.detectors import all_detectors
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    IncorrectDetectorInitialization,
)
from slither.detectors.scope import Scope, visit_scope, visit_shared

DATA = Path(__file__).resolve().parents[2] / "e2e/detectors/test_data"
INPUTS = [
    DATA / "shadowing-state/0.7.6/shadowing_state_variable.sol-0.7.6.zip",
    DATA / "locked-ether/0.7.6/locked_ether.sol-0.7.6.zip",
    DATA / "reentrancy-eth/0.8.10/non_reentrant_modifier.sol-0.8.10.zip",
]
SCOPED = [
    d
    for _, d in inspect.getmembers(all_detectors, inspect.isclass)
    if issubclass(d, AbstractDetector) and d.SCOPE is not None
]


@pytest.mark.parametrize("path", INPUTS, ids=lambda p: p.name)
def test_shared_traversal_matches_each_detector_alone(path: Path) -> None:
    slither = Slither(load_from_zip(str(path))[0])
    for detector in SCOPED:
        slither.register_detector(detector)
    for unit in slither.compilation_units:
        detectors = [d for d in slither.detectors if d.compilation_unit is unit]
        shared = visit_shared(unit, detectors)
        for detector in detectors:
            assert detector.SCOPE is not None
            alone = visit_scope(detector, detector.SCOPE)
            assert [r.data for r in shared[detector]] == [r.data for r in alone], detector.ARGUMENT


def test_scoped_detectors_exist() -> None:
    assert {d.SCOPE for d in SCOPED} >= {Scope.CONTRACTS, Scope.DERIVED_CONTRACTS}


class _Unscoped(AbstractDetector):
    ARGUMENT = "test-unscoped"
    HELP = "test"
    IMPACT = DetectorClassification.INFORMATIONAL
    CONFIDENCE = DetectorClassification.HIGH
    WIKI = "test"
    WIKI_TITLE = "test"
    WIKI_DESCRIPTION = "test"
    WIKI_RECOMMENDATION = "test"


def test_a_detector_needs_a_scope_or_detect() -> None:
    slither = Slither(load_from_zip(str(INPUTS[0]))[0])
    with pytest.raises(IncorrectDetectorInitialization, match="SCOPE"):
        slither.register_detector(_Unscoped)
