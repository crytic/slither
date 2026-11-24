from pathlib import Path

from slither import Slither
from slither.detectors.naming_convention.naming_convention import NamingConvention

EVENT_SOURCE = """
contract C {
    event bad_event(uint256 a);
    function Bad_fn() public { emit bad_event(1); }
}
"""


def test_event_is_reported_without_patch(tmp_path: Path, solc_binary_path) -> None:
    """Emit statements are not patched, so the event keeps its name and the rest is patched"""
    source = tmp_path / "event.sol"
    source.write_text(EVENT_SOURCE)
    slither = Slither(str(source), solc=solc_binary_path("0.8.19"), generate_patches=True)
    slither.register_detector(NamingConvention)
    results = {r["elements"][0]["type"]: r for rs in slither.run_detectors() for r in rs}
    assert "patches" not in results["event"]
    patches = next(iter(results["function"]["patches"].values()))
    assert {(patch["old_string"], patch["new_string"]) for patch in patches} == {
        ("Bad_fn", "badFn")
    }
