"""The printer fails on IR the text format cannot hold, instead of writing unreadable text."""

import pytest

from slither.slithir.text import load_slithir_file, print_function
from slither.slithir.text.printer import IRTextPrintError
from tests.unit.slithir.text.corpus import TEST_DATA


def test_inline_assembly_must_be_source_text() -> None:
    deposit = load_slithir_file(TEST_DATA / "vault.slithir").contracts[0].functions[0]
    deposit.nodes[1].add_inline_asm({"nodeType": "YulBlock"})
    with pytest.raises(IRTextPrintError, match="node 1: inline assembly is not source text"):
        print_function(deposit)
