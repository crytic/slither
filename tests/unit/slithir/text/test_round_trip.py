"""parse(print(ir)) rebuilds the same IR, for every file of the solc parsing corpus.

The corpus is stored as compilation artifacts, so these tests need no compiler.
"""

import pytest
from crytic_compile.utils.zip import load_from_zip

from slither import Slither
from slither.slithir.text import (
    build_compilation_unit,
    compare_compilation_units,
    print_compilation_unit,
)
from tests.unit.slithir.text.corpus import CORPUS, corpus_params, latest_corpus_zips


@pytest.mark.parametrize("ssa", [False, True], ids=["irs", "ssa"])
@pytest.mark.parametrize("zip_name", corpus_params(latest_corpus_zips()))
def test_corpus_round_trip(zip_name: str, ssa: bool) -> None:
    compilation = load_from_zip(str(CORPUS / zip_name))[0]
    slither = Slither(compilation, solc_force_legacy_json="legacy" in zip_name)
    for compilation_unit in slither.compilation_units:
        text = print_compilation_unit(compilation_unit, ssa=ssa)
        rebuilt = build_compilation_unit(text, zip_name)
        # Without SSA in the text, the builder regenerates it, and the SSA pass numbers
        # versions in an order that depends on set iteration: compare the SSA only when it
        # was printed
        assert compare_compilation_units(compilation_unit, rebuilt, ssa=ssa) == []
        assert print_compilation_unit(rebuilt, ssa=ssa) == text
