"""Regression tests for false positives and false negatives of detectors."""

from slither.detectors.statements.ecrecover import Ecrecover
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


ECRECOVER_SOURCE = """
pragma solidity 0.8.30;
contract E {
    event Signed(address signer);
    mapping(address => mapping(bytes32 => bool)) used;
    mapping(bytes32 => bool) usedFlat;
    uint counter;
    function emitted(bytes32 d, uint8 v, bytes32 r, bytes32 s) external {
        address signer = ecrecover(d, v, r, s);
        require(signer != address(0));
        emit Signed(ecrecover(d, v, r, s));
        usedFlat[d] = true;
        counter += 1;
    }
    function nestedRecord(bytes32 d, uint8 v, bytes32 r, bytes32 s) external {
        address signer = ecrecover(d, v, r, s);
        require(signer != address(0));
        require(!used[msg.sender][d]);
        used[msg.sender][d] = true;
        counter += 1;
    }
    function unrecorded(bytes32 d, uint8 v, bytes32 r, bytes32 s) external {
        address signer = ecrecover(d, v, r, s);
        require(signer != address(0));
        used[msg.sender][bytes32(0)] = true;
        counter += 1;
    }
}
"""


def test_ecrecover_event_and_nested_record(slither_from_solidity_source) -> None:
    """Emitting the recovered address authorizes nothing, and recording the digest in a
    nested mapping protects against replay."""
    with slither_from_solidity_source(ECRECOVER_SOURCE, "0.8.30") as slither:
        descriptions = _descriptions(slither, Ecrecover)
    assert len(descriptions) == 1
    assert descriptions[0].startswith("E.unrecorded(")
    assert "without replay protection" in descriptions[0]
