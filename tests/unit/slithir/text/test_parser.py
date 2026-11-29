"""Parsing and validation of hand-written SlithIR text."""

import pytest

from slither.slithir.text import parse_text
from slither.slithir.text.lexer import IRTextSyntaxError


HEADER = 'slithir.module {version = 1, language = solidity, compiler = "0.8.28"}\n'


@pytest.mark.parametrize(
    "body, message",
    [
        ("slithir.contrat @C {\n}\n", "line 2, column 1: expected a contract"),
        (
            "slithir.contract @C {\n  slithir.state @x : uint256 {visibility = intenral}\n}\n",
            "line 3, column 44: expected a visibility",
        ),
        (
            "slithir.contract @C {\n  slithir.func public @f() {\n  ^bb0 entry:\n  }\n}\n",
            "line 4, column 8: unknown block kind",
        ),
    ],
)
def test_misspelled_keywords_are_rejected(body: str, message: str) -> None:
    with pytest.raises(IRTextSyntaxError, match=message):
        parse_text(HEADER + body)
