"""
Differential test of the Vyper frontend: the bytecode compiled by Vyper (run in revm through
pyrevm) and the SlithIR of the same program (run by the SlithIR interpreter, on the IR and on
its SSA form) must agree on the status, the return or revert data, the logs and the storage of
fuzzed transactions.
"""

from pathlib import Path

import pytest

from slither.slithir.interpreter.difffuzz.fuzz import run_file

pytest.importorskip("pyrevm")

CORPUS_DIR = Path(__file__).resolve().parent / "corpus"
TEST_DATA_DIR = Path(__file__).resolve().parent.parent / "test_data"
# \`*_module.vy\` files are imported by other programs of the corpus
CORPUS = sorted(p for p in CORPUS_DIR.glob("*.vy") if not p.stem.endswith("_module"))
# Programs of the parsing tests; most transactions of some of them revert (calls to accounts
# without code), which still compares the revert paths
TEST_DATA = [
    *sorted(TEST_DATA_DIR.glob("*.vy")),
    TEST_DATA_DIR / "modules" / "main.vy",
]
# Programs with a feature the interpreter does not model: contract -> reason
UNSUPPORTED: dict[str, str] = {}
TRANSACTIONS = 80


@pytest.mark.parametrize("path", CORPUS, ids=lambda p: p.stem)
def test_corpus_matches_evm(path: Path) -> None:
    reports = run_file(path, "vyper", seed=0, transactions=TRANSACTIONS, ssa=True)
    assert [r.status for r in reports] == ["ok"], reports
    report = reports[0]
    assert report.transactions == TRANSACTIONS
    # The inputs must not only exercise reverting paths
    assert report.reverts < report.transactions


@pytest.mark.parametrize("path", TEST_DATA, ids=lambda p: p.stem)
def test_parsing_programs_match_evm(path: Path) -> None:
    reports = run_file(path, "vyper", seed=0, transactions=TRANSACTIONS, ssa=True)
    assert reports, path
    for report in reports:
        if report.contract in UNSUPPORTED:
            assert report.status == "unsupported"
            assert UNSUPPORTED[report.contract] in report.reason
        else:
            assert report.status == "ok", report
