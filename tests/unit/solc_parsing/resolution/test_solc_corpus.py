"""
The resolver agrees with solc on solc's own tests.

The tests come from the test/libsolidity directories of https://github.com/ethereum/solidity
listed in DIRECTORIES, fetched at a pinned commit when SLITHIR_CORPORA names "solc-resolution"
(e.g. SLITHIR_CORPORA=solc-resolution); they are not part of this repository. A case solc
0.8.33 rejects is skipped: syntax tests often test errors.
"""

import os
from pathlib import Path

import pytest

from slither.slithir.interpreter.difffuzz.corpora import PinnedRepo, cache_directory, fetch
from tests.unit.solc_parsing.resolution.solc_oracle import (
    check_against_solc,
    compile_asts,
    split_sources,
)

SOLC_TESTS = PinnedRepo(
    "https://github.com/ethereum/solidity",
    "08ec22bd62087af25ac665653b117b2c3e19c9ab",
    "test/libsolidity",
)
DIRECTORIES = (
    "syntaxTests/errors",
    "syntaxTests/events",
    "syntaxTests/freeFunctions",
    "syntaxTests/imports",
    "syntaxTests/inheritance",
    "syntaxTests/modifiers",
    "syntaxTests/multiSource",
    "syntaxTests/nameAndTypeResolution",
    "syntaxTests/scoping",
    "syntaxTests/userDefinedValueType",
    "syntaxTests/using",
    "syntaxTests/virtualLookup",
    "semanticTests/freeFunctions",
    "semanticTests/inheritance",
    "semanticTests/multiSource",
    "semanticTests/userDefinedValueType",
    "semanticTests/using",
    "semanticTests/various",
    "semanticTests/virtualFunctions",
)
SELECTED = "solc-resolution" in os.environ.get("SLITHIR_CORPORA", "").split(",")


def _cases() -> tuple[Path | None, list[Path]]:
    if not SELECTED:
        return None, []
    root = fetch(SOLC_TESTS, cache_directory())
    return root, sorted(case for d in DIRECTORIES for case in (root / d).rglob("*.sol"))


ROOT, CASES = _cases()


@pytest.mark.skipif(not SELECTED, reason="set SLITHIR_CORPORA=solc-resolution to run")
@pytest.mark.parametrize(
    "case", CASES, ids=[str(c.relative_to(ROOT)) for c in CASES] if ROOT else []
)
def test_resolution_matches_solc(case: Path, solc_binary_path) -> None:
    try:
        asts = compile_asts(solc_binary_path("0.8.33"), split_sources(case.read_text()))
    except AssertionError:
        pytest.skip("solc 0.8.33 rejects the case")
    assert check_against_solc(asts) == []
