"""Snapshots of the SlithIR text of a curated part of the solc parsing corpus.

To update them after an intentional change of the IR or of the format:
    pytest tests/unit/slithir/text/test_snapshots.py --insta update
"""

import pytest
from crytic_compile.utils.zip import load_from_zip

from slither import Slither
from slither.slithir.text import print_compilation_unit
from tests.unit.slithir.text.corpus import CORPUS, latest_corpus_zips


SNAPSHOT_SOURCES = {
    "assembly-functions.sol",
    "conditional-all.sol",
    "custom_error-0.8.4.sol",
    "for-all.sol",
    "functioncall-0.8.0.sol",
    "indexaccess-all.sol",
    "modifier-0.7.0.sol",
    "newexpression-0.5.0.sol",
    "push-all.sol",
    "return-all.sol",
    "struct-0.6.0.sol",
    "top-level-0.7.4.sol",
    "trycatch-0.6.0.sol",
    "tupleexpression-0.5.3.sol",
    "type-aliases.sol",
    "unchecked-0.8.0.sol",
    "user_defined_operators-0.8.19.sol",
    "using-for-global-0.8.0.sol",
    "while-all.sol",
    "yul-top-level-0.8.0.sol",
}

SNAPSHOT_ZIPS = [
    z for z in latest_corpus_zips() if z.split(".sol-")[0] + ".sol" in SNAPSHOT_SOURCES
]


def test_every_snapshot_source_exists() -> None:
    assert len(SNAPSHOT_ZIPS) == len(SNAPSHOT_SOURCES)


@pytest.mark.parametrize("zip_name", SNAPSHOT_ZIPS)
def test_slithir_text_snapshot(zip_name: str, snapshot) -> None:
    compilation = load_from_zip(str(CORPUS / zip_name))[0]
    slither = Slither(compilation, solc_force_legacy_json="legacy" in zip_name)
    text = "".join(print_compilation_unit(unit) for unit in slither.compilation_units)
    assert snapshot() == text
