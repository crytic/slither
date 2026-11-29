"""The command line entry point."""

import argparse

import pytest

from slither.__main__ import _unseen, needs_bytecode
from slither.printers.summary.evm import PrinterEVM
from slither.printers.summary.function import FunctionSummary


def test_findings_shared_by_compilations_are_reported_once() -> None:
    """A Vyper module analyzed with each of its importers gives the same finding once."""
    seen: set[str] = set()
    first = _unseen([{"id": "a"}, {"id": "b"}], seen)
    second = _unseen([{"id": "b"}, {"id": "c"}], seen)
    assert [r["id"] for r in first + second] == ["a", "b", "c"]


@pytest.mark.parametrize(
    ("printers", "json_types", "expected"),
    [
        ([], {"detectors"}, False),
        ([FunctionSummary], {"detectors", "printers"}, False),
        ([PrinterEVM], {"detectors"}, True),
        ([], {"detectors", "compilations"}, True),
    ],
    ids=["detectors", "ast-printer", "evm-printer", "compilations-json"],
)
def test_needs_bytecode(printers: list, json_types: set[str], expected: bool) -> None:
    """Foundry projects compile AST-only unless a printer or the JSON output reads bytecode."""
    args = argparse.Namespace(json_types=json_types)
    assert needs_bytecode(args, printers) is expected
