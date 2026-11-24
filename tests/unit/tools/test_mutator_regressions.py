"""Regressions for slither-mutate bugs found while typing slither/tools/mutator."""

import sys
from pathlib import Path

import pytest

from slither.tools.mutator.__main__ import main
from slither.tools.mutator.mutators.LIR import LIR
from slither.tools.mutator.utils.testing_generated_mutant import run_test_cmd

LITERALS = """
contract Literals {
    uint8 small = 0;
    bool flag = true;
    uint256 big = 5;

    function f() external pure returns (int16) {
        int16 y = 7;
        return y;
    }
}
"""


def test_run_test_cmd_verbose_timeout() -> None:
    # On timeout there is no process result: verbose mode dereferenced None (AttributeError)
    assert run_test_cmd("sleep 5", timeout=1, verbose=True) is False


def test_main_without_test_cmd(monkeypatch: pytest.MonkeyPatch) -> None:
    # Without --test-cmd, run_test_cmd(None) raised TypeError ("in" on None)
    monkeypatch.setattr(sys, "argv", ["slither-mutate", "does_not_exist.sol"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1


def test_lir_replacements(slither_from_solidity_source, tmp_path: Path) -> None:
    with slither_from_solidity_source(LITERALS) as slither:
        compilation_unit = slither.compilation_units[0]
        contract = compilation_unit.get_contract_from_name("Literals")[0]
        mutator = LIR(
            compilation_unit,
            1,
            "true",
            None,
            contract,
            None,
            False,
            tmp_path,
            [],
        )
        # bool has no integer bounds: ElementaryType.min raised and aborted the whole mutator
        result = mutator._mutate()

    patches = [patch for file_patches in result["patches"].values() for patch in file_patches]
    by_old = {}
    for patch in patches:
        by_old.setdefault(patch["old_string"], set()).add(patch["new_string"])

    # Bounds were ints compared with the literal's text: a mutant identical to the source was
    # generated (and reported as uncaught, since it cannot fail the tests)
    assert all(patch["new_string"] != patch["old_string"] for patch in patches)
    assert by_old["uint8 small = 0"] == {"uint8 small = 255", "uint8 small = 1"}
    # Replacements accumulated in a module-level list: uint8 bounds leaked into uint256 mutants
    assert by_old["uint256 big = 5"] == {
        "uint256 big = 0",
        f"uint256 big = {2**256 - 1}",
        "uint256 big = 1",
    }
    assert by_old["int16 y = 7"] == {"int16 y = -32768", "int16 y = 32767", "int16 y = -1"}
    assert not any(old.startswith("bool") for old in by_old)
