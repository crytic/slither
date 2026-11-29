"""
Name resolution cases written for the resolver, checked with solc as the oracle: each one
exercises a rule of the scope graph (block scoping, private members, aliases, same-named
declarations, import cycles, virtual lookup) that solc's own tests rarely depend on.
"""

from pathlib import Path

import pytest

from tests.unit.solc_parsing.resolution.solc_oracle import (
    check_against_solc,
    compile_asts,
    split_sources,
)

CASES_DIR = Path(__file__).resolve().parent / "test_data" / "cases"
CASES = sorted(CASES_DIR.glob("*.sol"))


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_case_matches_solc(case: Path, solc_binary_path) -> None:
    asts = compile_asts(solc_binary_path("0.8.33"), split_sources(case.read_text()))
    assert check_against_solc(asts) == []
