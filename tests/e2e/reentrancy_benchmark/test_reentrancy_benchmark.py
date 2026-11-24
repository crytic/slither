"""Reentrancy benchmark: labeled contracts covering the SAILFISH state-inconsistency classes.

Each contract in contracts/ declares, in its header:

    // @benchmark-solc <version>
    // @benchmark-class <class>
    // @benchmark-expect <detector> <Contract.function> <state variable>   (or "none")

The test runs the reentrancy detectors on the compiled contract and requires exactly the
expected findings: any other finding is a false positive, any missing one a false negative.

    python tests/e2e/reentrancy_benchmark/test_reentrancy_benchmark.py --compile
        compiles the contracts into zip artifacts (needs solc-select; run from the repository root)
    python tests/e2e/reentrancy_benchmark/test_reentrancy_benchmark.py --table
        prints the precision and recall per class
"""

import argparse
import os
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from crytic_compile import CryticCompile, save_to_zip
from crytic_compile.utils.zip import load_from_zip

from slither import Slither
from slither.detectors import all_detectors
from slither.detectors.abstract_detector import AbstractDetector

CONTRACTS = Path(__file__).parent / "contracts"

DETECTOR_NAMES = [
    "ReentrancyEth",
    "ReentrancyReadBeforeWritten",
    "ReadOnlyReentrancy",
    "TransactionOrderDependence",
]
VARIABLE_FIELDS = ("variables_written", "variables_read", "writer")

Finding = tuple[str, str, str]


@dataclass(frozen=True)
class Case:
    path: Path
    solc: str
    kind: str
    expected: frozenset[Finding]

    @property
    def artifact(self) -> Path:
        return self.path.with_name(f"{self.path.name}-{self.solc}.zip")


def _parse(path: Path) -> Case:
    solc, kind, expected = "", "", set()
    for line in path.read_text().splitlines():
        if not line.startswith("// @benchmark-"):
            continue
        key, _, value = line[len("// @benchmark-") :].partition(" ")
        if key == "solc":
            solc = value.strip()
        elif key == "class":
            kind = value.strip()
        elif key == "expect" and value.strip() != "none":
            detector, function, variable = value.split()
            expected.add((detector, function, variable))
    return Case(path, solc, kind, frozenset(expected))


CASES = [_parse(path) for path in sorted(CONTRACTS.glob("*.sol"))]


def _detectors() -> list[type[AbstractDetector]]:
    return [getattr(all_detectors, name) for name in DETECTOR_NAMES if hasattr(all_detectors, name)]


def _findings(result: dict[str, Any]) -> set[Finding]:
    elements = result["elements"]
    function = elements[0]
    parent = function["type_specific_fields"]["parent"]["name"]
    name = f"{parent}.{function['name'].split('(')[0]}"
    variables = {
        e["additional_fields"]["variable_name"]
        for e in elements
        if e.get("additional_fields", {}).get("underlying_type") in VARIABLE_FIELDS
    }
    return {(result["check"], name, variable) for variable in variables}


def run_case(case: Case) -> set[Finding]:
    slither = Slither(load_from_zip(str(case.artifact))[0])
    for detector in _detectors():
        slither.register_detector(detector)
    found: set[Finding] = set()
    for results in slither.run_detectors():
        for result in results:
            found |= _findings(result)
    return found


@pytest.mark.parametrize("case", CASES, ids=[c.path.stem for c in CASES])
def test_reentrancy_benchmark(case: Case) -> None:
    found = run_case(case)
    assert sorted(found - case.expected) == [], "false positives"
    assert sorted(case.expected - found) == [], "false negatives"


def _compile() -> None:
    from solc_select import solc_select

    for case in CASES:
        if not solc_select.artifact_path(case.solc).exists():
            solc_select.install_artifacts([case.solc])
        os.environ["SOLC_VERSION"] = case.solc
        target = os.path.relpath(case.path)
        compilation = CryticCompile(target, compile_force_framework="solc")
        save_to_zip([compilation], str(case.artifact))
        print(f"compiled {case.artifact.name}")


def _table() -> None:
    counts: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for case in CASES:
        found = run_case(case)
        row = counts[case.kind]
        row[0] += len(found & case.expected)
        row[1] += len(found - case.expected)
        row[2] += len(case.expected - found)
        for finding in sorted(found ^ case.expected):
            label = "FP" if finding in found else "FN"
            print(f"{label} {case.path.name}: {' '.join(finding)}", file=sys.stderr)
    print("| class | TP | FP | FN | precision | recall |")
    print("|---|---|---|---|---|---|")
    totals = [0, 0, 0]
    for kind in sorted(counts):
        tp, fp, fn = counts[kind]
        totals = [totals[0] + tp, totals[1] + fp, totals[2] + fn]
        print(_row(kind, tp, fp, fn))
    print(_row("all", *totals))


def _ratio(numerator: int, denominator: int) -> str:
    return f"{numerator / denominator:.2f}" if denominator else "-"


def _row(kind: str, tp: int, fp: int, fn: int) -> str:
    return f"| {kind} | {tp} | {fp} | {fn} | {_ratio(tp, tp + fp)} | {_ratio(tp, tp + fn)} |"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--compile", action="store_true")
    parser.add_argument("--table", action="store_true")
    arguments = parser.parse_args()
    if arguments.compile:
        _compile()
    if arguments.table:
        _table()
