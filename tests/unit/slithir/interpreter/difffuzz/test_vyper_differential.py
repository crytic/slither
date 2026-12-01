"""Generated Vyper programs: the interpreter (IR and SSA) must agree with Vyper's bytecode.

Set SLITHIR_VYPER_FUZZ_SEEDS to fuzz with more generated programs.
"""

import os

import pytest

from slither.slithir.interpreter.difffuzz.fuzz import run_generated_vyper


pytest.importorskip("pyrevm")

SEEDS = int(os.environ.get("SLITHIR_VYPER_FUZZ_SEEDS", "4"))


@pytest.mark.parametrize("seed", range(SEEDS))
def test_generated_vyper_program_matches_evm(seed: int) -> None:
    report, source = run_generated_vyper(seed, transactions=20, ssa=True)
    # A few generated programs do not compile (an assertion Vyper proves false): not these seeds
    assert report.status == "ok", f"{report}\n{source}"
    assert report.transactions == 20
    assert report.reverts < report.transactions
