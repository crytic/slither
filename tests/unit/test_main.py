"""The command line entry point."""

import argparse
import subprocess
import sys
from pathlib import Path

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


def test_compilation_error_is_reported_once(tmp_path: Path, solc_binary_path) -> None:
    """crytic/slither#2011: a solc error printed two chained tracebacks and the solc
    diagnostics twice"""
    source = tmp_path / "bad.sol"
    source.write_text(
        "pragma solidity ^0.8.0;\ncontract D { function f() public { uint x = 1 } }\n"
    )
    command = [sys.executable, "-m", "slither", source.name, "--solc", solc_binary_path("0.8.19")]
    command += ["--compile-force-framework", "solc"]
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, check=False)

    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "Traceback" not in output
    assert output.count("Expected ';' but got '}'") == 1
    assert "Compilation failed: solc reported the errors above" in output
