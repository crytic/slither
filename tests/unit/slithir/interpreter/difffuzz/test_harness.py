"""The differential harness reports every failure: a crash of Slither is not a compile error."""

from pathlib import Path

import pytest

from slither.slithir.interpreter.difffuzz import fuzz
from slither.slithir.interpreter.difffuzz.fuzz import run_file

pytest.importorskip("pyrevm")

PROGRAM = """// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;
contract C { function f() public payable returns (uint256) { return 7; } }
"""


def test_slither_crash_is_reported_as_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, solc_binary_path
) -> None:
    solc_binary_path("0.8.28")
    path = tmp_path / "c.sol"
    path.write_text(PROGRAM)

    def crash(*args: object, **kwargs: object) -> None:
        raise RuntimeError("parser bug")

    monkeypatch.setattr(fuzz, "Slither", crash)
    reports = run_file(path, "0.8.28", seed=0, transactions=1)
    assert [(r.status, r.reason) for r in reports] == [("crash", "RuntimeError: parser bug")]


def test_compile_error_is_reported_as_compile_error(tmp_path: Path, solc_binary_path) -> None:
    solc_binary_path("0.8.28")
    path = tmp_path / "bad.sol"
    path.write_text(PROGRAM.replace("return 7;", "return x;"))
    reports = run_file(path, "0.8.28", seed=0, transactions=1)
    assert [r.status for r in reports] == ["compile-error"]
    assert "x" in reports[0].reason
