"""Parsing and validation of hand-written SlithIR text."""

from slither.slithir.text.parser import Parser
from slither.slithir.text.syntax import BuiltinVariable, VariableRef


def test_upper_case_solidity_variable_is_a_binary_operand() -> None:
    op = Parser("$TMP_0: bool = ZERO_ADDRESS == %a\n").parse_operation()
    assert op.opcode == "BINARY" and op.operator == "=="
    left, right = op.operands
    assert isinstance(left, BuiltinVariable) and left.name == "ZERO_ADDRESS"
    assert isinstance(right, VariableRef) and right.name == "a"
