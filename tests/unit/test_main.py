"""The command line entry point."""

import argparse
import json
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


def test_unused_ignores_survive_deduplication(tmp_path: Path, solc_binary_path) -> None:
    """--warn-unused-ignores crashed with KeyError: 'id' when deduplicating results across
    compilation units, as the unused-directive result had no id"""
    source = tmp_path / "c.sol"
    source.write_text(
        "pragma solidity ^0.8.0;\ncontract C {\n"
        "    // slither-disable-next-line timestamp\n"
        "    function f() external {}\n}\n"
    )
    command = [sys.executable, "-m", "slither", source.name, "--solc", solc_binary_path("0.8.19")]
    command += ["--compile-force-framework", "solc", "--detect", "timestamp"]
    command += ["--warn-unused-ignores", "--json", "out.json"]
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, check=False)

    assert "Traceback" not in result.stdout + result.stderr
    detectors = json.loads((tmp_path / "out.json").read_text())["results"]["detectors"]
    assert [d["check"] for d in detectors] == ["unused-ignore-directive"]


def test_vyper_option_selects_the_compiler(tmp_path: Path) -> None:
    """--vyper names the Vyper compiler, as vyper= does in the Python API"""
    source = tmp_path / "c.vy"
    source.write_text("@external\ndef f():\n    pass\n")
    missing = str(tmp_path / "missing" / "vyper")
    command = [sys.executable, "-m", "slither", source.name, "--vyper", missing]
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, check=False)

    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert output.count(f"Vyper compiler not found: {missing}") == 1
    assert "Traceback" not in output


def test_unsupported_json_reports_why(tmp_path: Path) -> None:
    """crytic/slither#2501: a JSON target went to the --solc-ast loader, which failed with an
    empty "Invalid compilation:" error and a traceback"""
    target = tmp_path / "ast.json"
    target.write_text('{"nodeType": "SourceUnit"}')
    command = [sys.executable, "-m", "slither", target.name]
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, check=False)

    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "Traceback" not in output
    assert "Compilation failed: ast.json is not the expected format" in output


def _choose(detectors_to_run: str) -> list:
    from slither.__main__ import choose_detectors, get_detectors_and_printers

    detectors, _ = get_detectors_and_printers()
    args = argparse.Namespace(
        detectors_to_run=detectors_to_run,
        exclude_high=False,
        exclude_medium=False,
        exclude_low=False,
        exclude_informational=False,
        exclude_optimization=False,
        detectors_to_exclude=None,
        detectors_to_include=None,
    )
    return choose_detectors(args, detectors)


@pytest.mark.parametrize("detectors_to_run", ["all", "naming-convention,reentrancy-eth,timestamp"])
def test_detectors_run_by_impact(detectors_to_run: str) -> None:
    """Results are listed from high to low impact, whether all detectors run or a list of them
    (crytic/slither#2497; 900fda77c fixed the first and broke the second)"""
    impacts = [d.IMPACT for d in _choose(detectors_to_run)]
    assert impacts == sorted(impacts)
    assert len(impacts) > 1


def test_opt_in_detectors_run_only_when_named() -> None:
    """A detector with DEFAULT = False is left out of the default detectors"""
    default = {d.ARGUMENT for d in _choose("all")}
    named = {d.ARGUMENT for d in _choose("loop-index-overflow,arithmetic-before-widening")}
    assert "loop-index-overflow" not in default
    assert "arithmetic-before-widening" not in default
    assert "unused-declaration" not in default
    assert named == {"loop-index-overflow", "arithmetic-before-widening"}
