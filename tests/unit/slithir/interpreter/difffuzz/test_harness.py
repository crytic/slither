"""The differential harness reports every failure: a crash of Slither is not a compile error and a
transaction the EVM refuses to run is not a revert."""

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


def test_transaction_the_evm_refuses_is_an_error() -> None:
    from slither.slithir.interpreter.difffuzz.evm import EvmBackend, EvmError
    from slither.slithir.interpreter.difffuzz.harness import BLOCK

    evm = EvmBackend(BLOCK, trace=False)
    # The sender has no balance to pay the value: not a revert of the called code
    with pytest.raises(EvmError, match="LackOfFund"):
        evm.transact(0x1234, 0x5678, b"", value=5)
