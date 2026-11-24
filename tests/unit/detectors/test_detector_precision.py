"""Regression tests for false positives and false negatives of detectors."""

from slither.detectors.statements.type_based_tautology import TypeBasedTautology

SIGNED_RANGE = """
pragma solidity 0.8.30;
contract T {
    function strictlyAboveMin(int8 x) external pure returns (bool) { return x > -128; }
    function atLeastAboveMin(int8 x) external pure returns (bool) { return x >= -127; }
    function atLeastMin(int8 x) external pure returns (bool) { return x >= -128; }
    function belowMin(int8 x) external pure returns (bool) { return x < -128; }
}
"""


def _descriptions(slither, detector) -> list[str]:
    slither.register_detector(detector)
    return [r["description"] for results in slither.run_detectors() for r in results]


def test_tautology_signed_range_includes_minimum(slither_from_solidity_source) -> None:
    """int8 ranges over [-128, 127]: `x > -128` and `x >= -127` can be false."""
    with slither_from_solidity_source(SIGNED_RANGE, "0.8.30") as slither:
        descriptions = _descriptions(slither, TypeBasedTautology)
    reported = sorted(d.split("(")[0] for d in descriptions)
    assert reported == ["T.atLeastMin", "T.belowMin"]
