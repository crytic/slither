"""
The resolver agrees with solc on solc's own tests.

test_data/solc holds the tests of solc's test/libsolidity directories (syntaxTests/imports,
scoping, inheritance, using, nameAndTypeResolution, modifiers, events, errors, freeFunctions,
userDefinedValueType, multiSource; semanticTests/inheritance, virtualFunctions, using,
freeFunctions, userDefinedValueType, various) that solc 0.8.33 compiles without error. They are
copied from https://github.com/ethereum/solidity at commit
08ec22bd62087af25ac665653b117b2c3e19c9ab (GPL-3.0).
"""

from pathlib import Path

import pytest

from tests.unit.solc_parsing.resolution.solc_oracle import (
    check_against_solc,
    compile_asts,
    split_sources,
)

CORPUS = Path(__file__).resolve().parent / "test_data" / "solc"
CASES = sorted(CORPUS.rglob("*.sol"))


@pytest.mark.parametrize("case", CASES, ids=[str(c.relative_to(CORPUS)) for c in CASES])
def test_resolution_matches_solc(case: Path, solc_binary_path) -> None:
    asts = compile_asts(solc_binary_path("0.8.33"), split_sources(case.read_text()))
    assert check_against_solc(asts) == []
