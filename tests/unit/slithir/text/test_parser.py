"""Parsing and validation of hand-written SlithIR text."""

import pytest

from slither.slithir.text import parse_text
from slither.slithir.text.lexer import IRTextSyntaxError
from slither.slithir.text.parser import Parser
from slither.slithir.text.syntax import BuiltinVariable, VariableRef

HEADER = 'slithir 1\ncompiler solidity "0.8.28"\n'


def test_upper_case_solidity_variable_is_a_binary_operand() -> None:
    op = Parser("$TMP_0: bool = ZERO_ADDRESS == %a\n").parse_operation()
    assert op.opcode == "BINARY" and op.operator == "=="
    left, right = op.operands
    assert isinstance(left, BuiltinVariable) and left.name == "ZERO_ADDRESS"
    assert isinstance(right, VariableRef) and right.name == "a"


@pytest.mark.parametrize(
    "body, message",
    [
        ("contrat C {\n}\n", "line 3, column 1: expected a contract kind"),
        (
            "contract C {\n    state x: uint256 intenral\n}\n",
            "line 4, column 22: expected a visibility",
        ),
    ],
)
def test_misspelled_keywords_are_rejected(body: str, message: str) -> None:
    with pytest.raises(IRTextSyntaxError, match=message):
        parse_text(HEADER + body)
