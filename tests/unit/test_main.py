"""Tests for slither/__main__.py"""

import argparse

import pytest

from slither.__main__ import needs_bytecode
from slither.printers.summary.evm import PrinterEVM
from slither.printers.summary.function import FunctionSummary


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
    args = argparse.Namespace(json_types=json_types)
    assert needs_bytecode(args, printers) is expected
