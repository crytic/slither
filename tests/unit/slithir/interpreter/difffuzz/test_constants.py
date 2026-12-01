"""The constant evaluator agrees with solc bytecode run in revm on random literal-only constant
expressions (see slither.slithir.interpreter.difffuzz.constants)"""

import pytest

from slither.slithir.interpreter.difffuzz.constants import run

pytest.importorskip("pyrevm")


@pytest.mark.parametrize("seed", [1, 2])
def test_constants_match_evm(seed: int, solc_binary_path) -> None:
    solc_binary_path("0.8.28")
    report = run(400, seed, "0.8.28")
    assert report.mismatches == []
    assert report.generated - report.rejected_by_solc >= 100
