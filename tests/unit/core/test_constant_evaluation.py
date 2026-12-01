"""solc's semantics for constant expressions: exact rationals until a type is given, `/` and `%`
truncated toward zero, integer-only exponents and shifts, typed arithmetic checked or wrapped"""

from fractions import Fraction

import pytest

from slither.visitors.expression.constant_evaluation import (
    Integer,
    NotConstant,
    Rational,
    convert,
    evaluate,
    variable_value,
)
from slither.core.expressions import BinaryOperation
from slither.core.solidity_types import ElementaryType
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import Binary, Unary
from slither.slithir.variables import Constant

SOURCE = """
pragma solidity 0.8.19;
contract C {
    int constant MOD_OF_FRACTION = int((-(-5.2 % 3)) * 5);
    int constant NOT_TIMES_TWO = ~1 * 2;
    int constant DIV_NEGATIVE = -7 / int(2);
    int constant MOD_NEGATIVE = -7 % 3;
    int constant MOD_NEGATIVE_DIVISOR = 7 % -3;
    int constant TYPED_DIV = int(-7) / 2;
    int constant TYPED_MOD = int(-7) % 3;
    uint constant HALF_TIMES_FOUR = 2**-1 * 4;
    uint constant ALL_ONES = (1 << 256) - 1;
    int constant SHIFT_NEGATIVE = -5 >> 1;
    int constant SHIFT_FAR = -1 >> 300;
    uint8 constant TYPED_SHIFT = uint8(3) << 7;
    uint constant EXACT_DIVISION = 10 / 4 * 2;
    uint8 constant BYTE = 255;
    uint constant OVERFLOW = BYTE + 1;
    uint constant WIDENED = BYTE + uint(1);
    bytes2 constant PREFIX = bytes2(bytes4(0x11223344));
    function folded() public pure returns (int256, uint256) {
        return (int((-(-5.2 % 3)) * 5) + ~1 * 2, (1 << 256) - 1);
    }
}
"""

EXPECTED = {
    "MOD_OF_FRACTION": Integer(11, ElementaryType("int256")),
    "NOT_TIMES_TWO": Integer(-4, ElementaryType("int256")),
    "DIV_NEGATIVE": Integer(-3, ElementaryType("int256")),
    "MOD_NEGATIVE": Integer(-1, ElementaryType("int256")),
    "MOD_NEGATIVE_DIVISOR": Integer(1, ElementaryType("int256")),
    "TYPED_DIV": Integer(-3, ElementaryType("int256")),
    "TYPED_MOD": Integer(-1, ElementaryType("int256")),
    "HALF_TIMES_FOUR": Integer(2, ElementaryType("uint256")),
    "ALL_ONES": Integer(2**256 - 1, ElementaryType("uint256")),
    "SHIFT_NEGATIVE": Integer(-3, ElementaryType("int256")),
    "SHIFT_FAR": Integer(-1, ElementaryType("int256")),
    "TYPED_SHIFT": Integer(128, ElementaryType("uint8")),
    "EXACT_DIVISION": Integer(5, ElementaryType("uint256")),
    "WIDENED": Integer(256, ElementaryType("uint256")),
}


def _variables(slither) -> dict[str, StateVariable]:
    contract = slither.get_contract_from_name("C")[0]
    return {v.name: v for v in contract.state_variables if v.name is not None}


def test_rational_semantics(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as slither:
        variables = _variables(slither)
        for name, expected in EXPECTED.items():
            assert variable_value(variables[name]) == expected, name
        # BYTE + 1 is a uint8 addition: it reverts, so it has no value
        with pytest.raises(NotConstant):
            variable_value(variables["OVERFLOW"])
        assert variable_value(variables["PREFIX"]).value == bytes.fromhex("1122")


def test_fraction_is_no_integer(slither_from_solidity_source) -> None:
    """2**-1 is the rational 1/2, which solc does not convert to an integer type"""
    with slither_from_solidity_source(SOURCE) as slither:
        expression = _variables(slither)["HALF_TIMES_FOUR"].expression
        assert isinstance(expression, BinaryOperation)
        half = evaluate(expression.expression_left)
        assert half == Rational(Fraction(1, 2))
        with pytest.raises(NotConstant):
            convert(half, ElementaryType("uint256"), explicit=False)
        with pytest.raises(NotConstant):
            convert(half, ElementaryType("uint256"), explicit=True)


def test_literal_only_expressions_are_one_constant(slither_from_solidity_source) -> None:
    """Folded without operations: no checked `~1 * 2`, and `1 << 256` does not wrap to 0"""
    with slither_from_solidity_source(SOURCE) as slither:
        function = slither.get_contract_from_name("C")[0].get_function_from_signature("folded()")
        operations = [ir for node in function.nodes for ir in node.irs]
        assert not any(isinstance(ir, Unary) for ir in operations)
        binaries = [ir for ir in operations if isinstance(ir, Binary)]
        # Only the int256 addition of the two folded constants
        assert len(binaries) == 1
        constants = {
            (read.value, read.original_value)
            for ir in operations
            for read in ir.read
            if isinstance(read, Constant)
        }
        assert (11, "(-(-5.2 % 3)) * 5") in constants
        assert (-4, "~1 * 2") in constants
        assert (2**256 - 1, "(1 << 256) - 1") in constants


LEGACY_SOURCE = """
pragma solidity 0.6.12;
contract C {
    uint constant MAX = uint(-1);
    int8 constant WRAPPED = int8(uint8(200));
}
"""


def test_explicit_conversions_wrap_before_0_8(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(LEGACY_SOURCE, "0.6.12") as slither:
        variables = _variables(slither)
        assert variable_value(variables["MAX"]) == Integer(2**256 - 1, ElementaryType("uint256"))
        assert variable_value(variables["WRAPPED"]) == Integer(-56, ElementaryType("int8"))
