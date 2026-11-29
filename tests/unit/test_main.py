"""The command line entry point."""

from slither.__main__ import _unseen


def test_findings_shared_by_compilations_are_reported_once() -> None:
    """A Vyper module analyzed with each of its importers gives the same finding once."""
    seen: set[str] = set()
    first = _unseen([{"id": "a"}, {"id": "b"}], seen)
    second = _unseen([{"id": "b"}, {"id": "c"}], seen)
    assert [r["id"] for r in first + second] == ["a", "b", "c"]
