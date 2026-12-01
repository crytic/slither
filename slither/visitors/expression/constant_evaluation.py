"""Compile-time values of constant expressions, with solc's semantics.

A literal-only expression (`-5.2 % 3`, `2**256 - 1`, `~1 * 2`) is an untyped rational that solc
computes exactly, within 4096 bits. It gets a type only when it is converted or combined with a
typed operand, and it must then be an integer that fits. `/` and `%` truncate toward zero, `%`
taking the sign of the dividend. Typed arithmetic wraps when unchecked, and has no value when
checked arithmetic would revert. Explicit conversions wrap: solc 0.8 rejects the conversions of
literals that do not fit, so only older code has them (`uint(-1)`).
"""

import operator
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from typing import TYPE_CHECKING, assert_never
from weakref import WeakKeyDictionary

from Crypto.Hash import keccak

from slither.core.expressions import (
    AssignmentOperation,
    BinaryOperation,
    BinaryOperationType,
    CallExpression,
    ConditionalExpression,
    ElementaryTypeNameExpression,
    Identifier,
    IndexAccess,
    IndexRangeAccess,
    Literal,
    MemberAccess,
    NewArray,
    NewContract,
    NewElementaryType,
    TupleExpression,
    TypeConversion,
    UnaryOperation,
    UnaryOperationType,
    as_any_expression,
)
from slither.core.expressions.expression import Expression
from slither.core.expressions.tuple_expression import unparenthesized
from slither.core.solidity_types.elementary_type import Byte, ElementaryType, Int, Uint
from slither.core.solidity_types.type import Type
from slither.core.variables.variable import Variable
from slither.exceptions import SlitherError
from slither.utils.integer_conversion import convert_string_to_fraction

if TYPE_CHECKING:
    from slither.core.declarations import Enum


class NotConstant(Exception):
    """The expression has no compile-time value: it is not constant, or solc rejects it"""


@dataclass(frozen=True, slots=True)
class Rational:
    """An untyped number: a number literal, or number literals combined"""

    value: Fraction

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True, slots=True)
class Integer:
    """A value of an integer type: intN, uintN or address (an enum value is a uint8)"""

    value: int
    type: ElementaryType

    def __str__(self) -> str:
        return f"{self.value}:{self.type}"


@dataclass(frozen=True, slots=True)
class FixedBytes:
    """A bytesN value, N being the length of value"""

    value: bytes

    def __str__(self) -> str:
        return f"0x{self.value.hex()}:bytes{len(self.value)}"


@dataclass(frozen=True, slots=True)
class ByteString:
    """A string or bytes value; hex_written for a literal solc gives in hex (not UTF-8)"""

    value: bytes
    hex_written: bool = False

    def __str__(self) -> str:
        return f"0x{self.value.hex()}:bytes"


Value = Rational | Integer | FixedBytes | ByteString | bool

_MAX_BITS = 4096
_INTEGER_NAMES = frozenset([*Int, *Uint, "address"])
_KECCAK = ("keccak256(bytes)", "keccak256()")
_ADDRESS = ElementaryType("address")
_UINT8 = ElementaryType("uint8")
_UINT256 = ElementaryType("uint256")


def keccak256(data: bytes) -> bytes:
    return keccak.new(digest_bits=256, data=data).digest()


###################################################################################
# region Integers
###################################################################################


def _bounds(integer_type: ElementaryType) -> tuple[int, int]:
    bits = integer_type.size
    if integer_type.name in Int:
        return -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    return 0, (1 << bits) - 1


def _wrap(value: int, integer_type: ElementaryType) -> int:
    low, high = _bounds(integer_type)
    return (value - low) % (high - low + 1) + low


def _fits(value: int, integer_type: ElementaryType) -> bool:
    low, high = _bounds(integer_type)
    return low <= value <= high


def _integer(value: int, integer_type: ElementaryType, checked: bool) -> Integer:
    """value in integer_type: a checked overflow reverts, so it has no value"""
    if _fits(value, integer_type):
        return Integer(value, integer_type)
    if checked:
        raise NotConstant(f"{value} overflows {integer_type}")
    return Integer(_wrap(value, integer_type), integer_type)


def _widens(source: ElementaryType, target: ElementaryType) -> bool:
    """Whether every source value is a target value (an implicit conversion)"""
    if source == target:
        return True
    if _ADDRESS in (source, target):
        return False
    source_low, source_high = _bounds(source)
    target_low, target_high = _bounds(target)
    return target_low <= source_low and source_high <= target_high


def _divide(left: int, right: int) -> int:
    """Integer division truncated toward zero"""
    if right == 0:
        raise NotConstant("division by zero")
    quotient = abs(left) // abs(right)
    return quotient if (left < 0) == (right < 0) else -quotient


def _remainder(left: int, right: int) -> int:
    return left - right * _divide(left, right)


_INTEGER_OPERATIONS: dict[BinaryOperationType, Callable[[int, int], int]] = {
    BinaryOperationType.ADDITION: operator.add,
    BinaryOperationType.SUBTRACTION: operator.sub,
    BinaryOperationType.MULTIPLICATION: operator.mul,
    BinaryOperationType.DIVISION: _divide,
    BinaryOperationType.MODULO: _remainder,
    BinaryOperationType.AND: operator.and_,
    BinaryOperationType.OR: operator.or_,
    BinaryOperationType.CARET: operator.xor,
}


def _integer_operation(
    operation: BinaryOperationType, left: Integer, right: int, checked: bool
) -> Integer:
    function = _INTEGER_OPERATIONS.get(operation)
    if function is None:
        raise NotConstant(f"{operation} is not an integer operation")
    return _integer(function(left.value, right), left.type, checked)


def _integer_power(base: Integer, exponent: int, checked: bool) -> Integer:
    if exponent < 0:
        raise NotConstant(f"negative exponent {exponent}")
    integer_type = base.type
    if abs(base.value) > 1 and exponent > integer_type.size:
        if checked:
            raise NotConstant(f"{base.value} ** {exponent} overflows {integer_type}")
        wrapped = pow(base.value, exponent, 1 << integer_type.size)
        return Integer(_wrap(wrapped, integer_type), integer_type)
    return _integer(base.value**exponent, integer_type, checked)


def _integer_shift(operation: BinaryOperationType, value: Integer, amount: int) -> Integer:
    """Shifts never overflow: `<<` drops the high bits, `>>` rounds toward negative infinity"""
    if amount < 0:
        raise NotConstant(f"negative shift amount {amount}")
    bits = value.type.size
    if operation is BinaryOperationType.LEFT_SHIFT:
        shifted = value.value << min(amount, bits)
    else:
        shifted = value.value >> min(amount, bits)
    return Integer(_wrap(shifted, value.type), value.type)


# endregion
###################################################################################
# region Rationals
###################################################################################


def _rational(value: Fraction) -> Rational:
    """value, if solc can represent it"""
    numerator_msb = abs(value.numerator).bit_length() - 1
    denominator_msb = value.denominator.bit_length() - 1
    if max(numerator_msb, denominator_msb) > _MAX_BITS:
        raise NotConstant("the precision of rational constants is limited to 4096 bits")
    return Rational(value)


def _whole(value: Fraction, what: str) -> int:
    if value.denominator != 1:
        raise NotConstant(f"{what} is the fractional {value}")
    return value.numerator


def _rational_divide(left: Fraction, right: Fraction) -> Fraction:
    if right == 0:
        raise NotConstant("division by zero")
    return left / right


def _rational_remainder(left: Fraction, right: Fraction) -> Fraction:
    """`%` with the sign of the dividend (`-5.2 % 3` is -2.2), not Python's floored one"""
    if right == 0:
        raise NotConstant("modulo by zero")
    return left - right * int(left / right)


def _rational_bitwise(
    function: Callable[[int, int], int],
) -> Callable[[Fraction, Fraction], Fraction]:
    def bitwise(left: Fraction, right: Fraction) -> Fraction:
        return Fraction(function(_whole(left, "an operand"), _whole(right, "an operand")))

    return bitwise


_RATIONAL_OPERATIONS: dict[BinaryOperationType, Callable[[Fraction, Fraction], Fraction]] = {
    BinaryOperationType.ADDITION: operator.add,
    BinaryOperationType.SUBTRACTION: operator.sub,
    BinaryOperationType.MULTIPLICATION: operator.mul,
    BinaryOperationType.DIVISION: _rational_divide,
    BinaryOperationType.MODULO: _rational_remainder,
    BinaryOperationType.AND: _rational_bitwise(operator.and_),
    BinaryOperationType.OR: _rational_bitwise(operator.or_),
    BinaryOperationType.CARET: _rational_bitwise(operator.xor),
}


def _msb(value: int) -> int:
    return max(abs(value).bit_length() - 1, 0)


def _rational_power(base: Fraction, exponent: Fraction) -> Fraction:
    """solc's `**` on rationals: an integer exponent, and a result solc can represent"""
    power = _whole(exponent, "the exponent")
    if power == 0:
        return Fraction(1)
    if base == 0 and power < 0:
        raise NotConstant("0 to a negative power")
    if base in (0, 1):
        return base
    if base == -1:
        return Fraction(1 if power % 2 == 0 else -1)
    if max(_msb(base.numerator), _msb(base.denominator)) * abs(power) > _MAX_BITS:
        raise NotConstant("the precision of rational constants is limited to 4096 bits")
    return base**power


def _rational_shift(operation: BinaryOperationType, value: Fraction, amount: Fraction) -> Fraction:
    number = _whole(value, "the shifted value")
    shift = _whole(amount, "the shift amount")
    if shift < 0:
        raise NotConstant(f"negative shift amount {shift}")
    if operation is BinaryOperationType.LEFT_SHIFT:
        if number != 0 and _msb(number) + shift > _MAX_BITS:
            raise NotConstant("the precision of rational constants is limited to 4096 bits")
        return Fraction(number << shift)
    return Fraction(number >> min(shift, number.bit_length()))


# endregion
###################################################################################
# region Operators
###################################################################################

_SHIFTS = (BinaryOperationType.LEFT_SHIFT, BinaryOperationType.RIGHT_SHIFT)

_COMPARISONS: dict[BinaryOperationType, Callable[[Fraction, Fraction], bool]] = {
    BinaryOperationType.LESS: operator.lt,
    BinaryOperationType.LESS_EQUAL: operator.le,
    BinaryOperationType.GREATER: operator.gt,
    BinaryOperationType.GREATER_EQUAL: operator.ge,
    BinaryOperationType.EQUAL: operator.eq,
    BinaryOperationType.NOT_EQUAL: operator.ne,
}

_EQUALITIES = (BinaryOperationType.EQUAL, BinaryOperationType.NOT_EQUAL)


def _shift_amount(amount: Value) -> int:
    if isinstance(amount, Rational):
        return _whole(amount.value, "the shift amount")
    if isinstance(amount, Integer):
        return amount.value
    raise NotConstant(f"{amount} is not a shift amount")


def _word(value: Rational) -> Integer:
    """The type of a literal shifted or raised by a typed value (`1 << x`, `2 ** x`): uint256,
    or int256 when it is negative (Solidity 0.7)"""
    word = ElementaryType("int256" if value.value < 0 else "uint256")
    return _to_integer(value, word, explicit=False)


def _shift(operation: BinaryOperationType, value: Value, amount: Value) -> Value:
    if isinstance(value, Rational) and isinstance(amount, Rational):
        return _rational(_rational_shift(operation, value.value, amount.value))
    if isinstance(value, Rational):
        value = _word(value)
    if isinstance(value, Integer):
        return _integer_shift(operation, value, _shift_amount(amount))
    raise NotConstant(f"cannot shift {value} by {amount}")


def _power(base: Value, exponent: Value, checked: bool) -> Value:
    if isinstance(base, Rational) and isinstance(exponent, Rational):
        return _rational(_rational_power(base.value, exponent.value))
    if isinstance(exponent, Integer) and exponent.type.name in Int:
        raise NotConstant("the exponent cannot be of a signed type")
    if isinstance(base, Rational):
        base = _word(base)
    if isinstance(base, Integer):
        return _integer_power(base, _shift_amount(exponent), checked)
    raise NotConstant(f"cannot raise {base} to {exponent}")


def _common_integers(left: Integer, right: Integer) -> tuple[Integer, Integer]:
    if _widens(left.type, right.type):
        return Integer(left.value, right.type), right
    if _widens(right.type, left.type):
        return left, Integer(right.value, left.type)
    raise NotConstant(f"{left.type!s} and {right.type!s} have no common type")


def _common(left: Value, right: Value) -> tuple[Value, Value]:
    """The operands of a binary operator converted to their common type"""
    if isinstance(left, Rational) and isinstance(right, Integer):
        return convert(left, right.type, explicit=False), right
    if isinstance(left, Integer) and isinstance(right, Rational):
        return left, convert(right, left.type, explicit=False)
    if isinstance(left, Integer) and isinstance(right, Integer):
        return _common_integers(left, right)
    if isinstance(left, FixedBytes) and isinstance(right, FixedBytes):
        size = max(len(left.value), len(right.value))
        return FixedBytes(left.value.ljust(size, b"\0")), FixedBytes(right.value.ljust(size, b"\0"))
    return left, right


def _comparable(value: Value) -> Fraction:
    """value as a number: bytesN are compared as big-endian integers"""
    if isinstance(value, (Rational, Integer, bool)):
        return Fraction(value if isinstance(value, bool) else value.value)
    if isinstance(value, FixedBytes):
        return Fraction(int.from_bytes(value.value, "big"))
    raise NotConstant(f"{value} cannot be compared")


def _compare(operation: BinaryOperationType, left: Value, right: Value) -> bool:
    if type(left) is not type(right):
        raise NotConstant(f"cannot compare {left} and {right}")
    if isinstance(left, bool) and operation not in _EQUALITIES:
        raise NotConstant(f"bools have no {operation}")
    return _COMPARISONS[operation](_comparable(left), _comparable(right))


def _logical(operation: BinaryOperationType, left: bool, right: bool) -> bool:
    if operation is BinaryOperationType.ANDAND:
        return left and right
    if operation is BinaryOperationType.OROR:
        return left or right
    raise NotConstant(f"bools have no {operation}")


def _bitwise_bytes(operation: BinaryOperationType, left: bytes, right: bytes) -> FixedBytes:
    if operation not in (
        BinaryOperationType.AND,
        BinaryOperationType.OR,
        BinaryOperationType.CARET,
    ):
        raise NotConstant(f"bytesN have no {operation}")
    function = _INTEGER_OPERATIONS[operation]
    result = function(int.from_bytes(left, "big"), int.from_bytes(right, "big"))
    return FixedBytes(result.to_bytes(len(left), "big"))


def _same_type_operation(
    operation: BinaryOperationType, left: Value, right: Value, checked: bool
) -> Value:
    result: Value
    if isinstance(left, Rational) and isinstance(right, Rational):
        function = _RATIONAL_OPERATIONS.get(operation)
        if function is None:
            raise NotConstant(f"rationals have no {operation}")
        result = _rational(function(left.value, right.value))
    elif isinstance(left, Integer) and isinstance(right, Integer):
        result = _integer_operation(operation, left, right.value, checked)
    elif isinstance(left, FixedBytes) and isinstance(right, FixedBytes):
        result = _bitwise_bytes(operation, left.value, right.value)
    elif isinstance(left, bool) and isinstance(right, bool):
        result = _logical(operation, left, right)
    else:
        raise NotConstant(f"cannot compute {left} {operation} {right}")
    return result


def _binary(operation: BinaryOperationType, left: Value, right: Value, checked: bool) -> Value:
    """The value of `left operation right`"""
    if operation in _SHIFTS:
        return _shift(operation, left, right)
    if operation is BinaryOperationType.POWER:
        return _power(left, right, checked)
    left, right = _common(left, right)
    if operation in _COMPARISONS:
        return _compare(operation, left, right)
    return _same_type_operation(operation, left, right, checked)


def _negate(value: Value, checked: bool) -> Value:
    if isinstance(value, Rational):
        return Rational(-value.value)
    if isinstance(value, Integer) and (value.type.name in Int or not checked):
        return _integer(-value.value, value.type, checked)
    raise NotConstant(f"cannot negate {value}")


def _bitwise_not(value: Value) -> Value:
    if isinstance(value, Rational):
        return Rational(Fraction(~_whole(value.value, "the operand of ~")))
    if isinstance(value, Integer):
        return Integer(_wrap(~value.value, value.type), value.type)
    if isinstance(value, FixedBytes):
        return FixedBytes(bytes(byte ^ 0xFF for byte in value.value))
    raise NotConstant(f"cannot invert {value}")


def _unary(operation: UnaryOperationType, value: Value, checked: bool) -> Value:
    """The value of `operation value`"""
    if operation is UnaryOperationType.MINUS_PRE:
        return _negate(value, checked)
    if operation is UnaryOperationType.TILD:
        return _bitwise_not(value)
    if operation is UnaryOperationType.BANG and isinstance(value, bool):
        return not value
    raise NotConstant(f"{operation} {value} is not a constant")


# endregion
###################################################################################
# region Conversions
###################################################################################


def _elementary(target: Type) -> ElementaryType:
    """The elementary type a value of target is represented with"""
    from slither.core.declarations import Contract, Enum
    from slither.core.solidity_types import TypeAlias, UserDefinedType

    if isinstance(target, ElementaryType):
        return target
    if isinstance(target, TypeAlias):
        return target.type
    if isinstance(target, UserDefinedType) and isinstance(target.type, Contract):
        return _ADDRESS
    if isinstance(target, UserDefinedType) and isinstance(target.type, Enum):
        return _UINT8
    raise NotConstant(f"{target} has no constant values")


def _to_integer(value: Value, target: ElementaryType, explicit: bool) -> Integer:
    if isinstance(value, Rational):
        number = _whole(value.value, f"the {target} value")
        if not (explicit or _fits(number, target)):
            raise NotConstant(f"{number} does not fit in {target}")
        return Integer(_wrap(number, target), target)
    if isinstance(value, Integer) and (explicit or _widens(value.type, target)):
        return Integer(_wrap(value.value, target), target)
    if isinstance(value, FixedBytes) and explicit:
        return Integer(_wrap(int.from_bytes(value.value, "big"), target), target)
    raise NotConstant(f"{value} is not convertible to {target}")


def _to_fixed_bytes(value: Value, size: int, explicit: bool) -> FixedBytes:
    if isinstance(value, (FixedBytes, ByteString)) and (explicit or len(value.value) <= size):
        return FixedBytes(value.value[:size].ljust(size, b"\0"))
    if isinstance(value, Integer) and explicit:
        return FixedBytes((value.value % (1 << (8 * size))).to_bytes(size, "big"))
    if isinstance(value, Rational):
        number = _whole(value.value, f"the bytes{size} value")
        if 0 <= number < 1 << (8 * size) or explicit:
            return FixedBytes((number % (1 << (8 * size))).to_bytes(size, "big"))
    raise NotConstant(f"{value} is not convertible to bytes{size}")


def integer_value(value: Value) -> int:
    """The integer value is, whatever its type: solc evaluates array lengths and storage
    layout bases on values, as in `uint[-a]` with `int8 constant a = -7`"""
    if isinstance(value, Rational):
        return _whole(value.value, "the integer")
    if isinstance(value, Integer):
        return value.value
    raise NotConstant(f"{value} is not an integer")


def convert(value: Value, target: Type, explicit: bool) -> Value:
    """value converted to target, explicitly (`uint8(x)`) or implicitly (an operand, an
    initializer)"""
    elementary = _elementary(target)
    name = elementary.name
    if name in _INTEGER_NAMES:
        return _to_integer(value, elementary, explicit)
    if name in ("bytes", "string") and isinstance(value, ByteString):
        return value
    if name in Byte and name != "bytes":
        return _to_fixed_bytes(value, elementary.size // 8, explicit)
    if name == "bool" and isinstance(value, bool):
        return value
    raise NotConstant(f"{value} is not convertible to {target}")


# endregion
###################################################################################
# region Expressions
###################################################################################


def _number(text: str | int | bytes) -> Rational:
    try:
        return _rational(convert_string_to_fraction(text))
    except (ValueError, SlitherError) as error:
        raise NotConstant(f"{text} is not a number: {error}") from error


def _literal(literal: Literal) -> Value:
    type_name = str(literal.type)
    value = literal.value
    if type_name == "bool":
        return value in ("true", True)
    if type_name in ("string", "bytes") and isinstance(value, bytes):
        return ByteString(value, hex_written=True)
    if type_name in ("string", "bytes"):
        if literal.hex_written:
            return ByteString(bytes.fromhex(str(value)[2:]), hex_written=True)
        return ByteString(str(value).encode("utf8"))
    number = _number(literal.converted_value)
    if type_name == "address":
        return Integer(_whole(number.value, "an address"), _ADDRESS)
    return number


@dataclass(frozen=True, slots=True)
class _Cached:
    """The value of a constant variable for its expression, or why it has none"""

    expression: Expression
    value: Value | None
    error: str


_VARIABLE_VALUES: "WeakKeyDictionary[Variable, _Cached]" = WeakKeyDictionary()


def _evaluate_variable(variable_type: Type, expression: Expression) -> _Cached:
    try:
        value = convert(evaluate(expression), variable_type, explicit=False)
    except NotConstant as error:
        return _Cached(expression, None, str(error))
    return _Cached(expression, value, "")


def variable_value(variable: Variable) -> Value:
    """The value of a constant variable, of its declared type (computed once). Untyped while
    its declaration is parsed, as Vyper's `DynArray[uint256, MAX]` does."""
    expression = variable.expression
    if not variable.is_constant or expression is None:
        raise NotConstant(f"{variable.name} is not a constant")
    variable_type = variable.type
    if not isinstance(variable_type, Type):
        return evaluate(expression)
    cached = _VARIABLE_VALUES.get(variable)
    if cached is None or cached.expression is not expression:
        # A cycle (solc rejects them) finds this entry
        _VARIABLE_VALUES[variable] = _Cached(expression, None, f"{variable.name} is cyclic")
        cached = _evaluate_variable(variable_type, expression)
        _VARIABLE_VALUES[variable] = cached
    if cached.value is None:
        raise NotConstant(cached.error)
    return cached.value


def enum_of_type_argument(type_expression: Expression) -> "Enum | None":
    """The enum given to type(): `E`, or `C.E` for an enum of another contract.

    None when the contract has no such enum.
    """
    from slither.core.declarations import Contract, EnumContract, EnumTopLevel

    if isinstance(type_expression, MemberAccess):
        contract_expression = type_expression.expression
        assert isinstance(contract_expression, Identifier)
        contract = contract_expression.value
        assert isinstance(contract, Contract)
        return next((e for e in contract.enums if e.name == type_expression.member_name), None)
    assert isinstance(type_expression, Identifier)
    enum = type_expression.value
    assert isinstance(enum, (EnumContract, EnumTopLevel))
    return enum


def _type_bound(type_call: CallExpression, bound: str) -> Integer:
    """type(T).min or type(T).max, for an integer type or an enum"""
    from slither.core.declarations import SolidityFunction

    called = type_call.called
    if not (isinstance(called, Identifier) and called.value == SolidityFunction("type()")):
        raise NotConstant(f"{type_call}.{bound} is not a constant")
    [argument] = type_call.arguments
    if isinstance(argument, ElementaryTypeNameExpression):
        integer_type = argument.type
        if not (isinstance(integer_type, ElementaryType) and integer_type.name in _INTEGER_NAMES):
            raise NotConstant(f"{integer_type} has no {bound}")
        low, high = _bounds(integer_type)
        return Integer(high if bound == "max" else low, integer_type)
    enum = enum_of_type_argument(argument)
    if enum is None:
        raise NotConstant(f"no enum {argument}")
    return Integer(enum.max if bound == "max" else enum.min, _UINT8)


def _member_of(declaration: object, member: str) -> Value:
    """`E.A` for an enum E, `C.X` for a constant X of a contract C"""
    from slither.core.declarations import Contract, Enum

    if isinstance(declaration, Enum) and member in declaration.values:
        return Integer(declaration.values.index(member), _UINT8)
    if isinstance(declaration, Contract):
        variable = declaration.variables_as_dict.get(member)
        if variable is not None:
            return variable_value(variable)
    raise NotConstant(f"{declaration}.{member} is not a constant")


def _member_access(access: MemberAccess) -> Value:
    accessed = unparenthesized(access.expression)
    member = access.member_name
    if isinstance(accessed, CallExpression) and member in ("min", "max"):
        return _type_bound(accessed, member)
    if isinstance(accessed, Identifier):
        return _member_of(accessed.value, member)
    raise NotConstant(f"{access} is not a constant")


def _erc7201(namespace: bytes) -> int:
    """keccak256(abi.encode(uint256(keccak256(id)) - 1)) & ~bytes32(uint256(0xff))"""
    inner = int.from_bytes(keccak256(namespace), "big")
    outer = keccak256(((inner - 1) % (1 << 256)).to_bytes(32, "big"))
    return int.from_bytes(outer, "big") & ~0xFF


def _builtin(name: str, arguments: list[Value]) -> Value:
    if len(arguments) != 1 or not isinstance(arguments[0], ByteString):
        raise NotConstant(f"{name} of {arguments} is not a constant")
    data = arguments[0].value
    if name in _KECCAK:
        return FixedBytes(keccak256(data))
    if name == "erc7201(string)":
        return Integer(_erc7201(data), _UINT256)
    raise NotConstant(f"{name} is not a constant")


def _call(call: CallExpression, checked: bool) -> Value:
    """A hash of a constant, or a user defined value type wrapping or unwrapping one"""
    from slither.core.declarations import SolidityFunction
    from slither.core.solidity_types import TypeAlias

    called = call.called
    arguments = [evaluate(argument, checked) for argument in call.arguments]
    if isinstance(called, MemberAccess) and len(arguments) == 1:
        alias = called.expression
        alias_type = alias.value if isinstance(alias, Identifier) else None
        if isinstance(alias_type, TypeAlias) and called.member_name == "wrap":
            return convert(arguments[0], alias_type, explicit=False)
        if isinstance(alias_type, TypeAlias) and called.member_name == "unwrap":
            return arguments[0]
    if isinstance(called, Identifier) and isinstance(called.value, SolidityFunction):
        return _builtin(called.value.name, arguments)
    raise NotConstant(f"{call} is not a constant")


def _index(base: Value, index: Value) -> FixedBytes:
    """A byte of a constant byte string, as in `b[0]` with `bytes constant b = hex"03"`"""
    if not isinstance(base, (FixedBytes, ByteString)):
        raise NotConstant(f"{base} cannot be indexed")
    position = _shift_amount(index)
    if not 0 <= position < len(base.value):
        raise NotConstant(f"index {position} out of bounds")
    return FixedBytes(base.value[position : position + 1])


def _operation(node: UnaryOperation | BinaryOperation, checked: bool) -> Value:
    if isinstance(node, UnaryOperation):
        return _unary(node.type, evaluate(node.expression, checked), checked)
    left = evaluate(node.expression_left, checked)
    right = evaluate(node.expression_right, checked)
    return _binary(node.type, left, right, checked)


def _wrapped(node: TupleExpression | TypeConversion, checked: bool) -> Value:
    """`(e)`, and the conversion `T(e)`"""
    if isinstance(node, TypeConversion):
        return convert(evaluate(node.expression, checked), node.type, explicit=True)
    components = node.expressions
    if len(components) != 1 or components[0] is None:
        raise NotConstant(f"the tuple {node} is not a constant")
    return evaluate(components[0], checked)


def _access(node: CallExpression | MemberAccess | IndexAccess, checked: bool) -> Value:
    if isinstance(node, CallExpression):
        return _call(node, checked)
    if isinstance(node, MemberAccess):
        return _member_access(node)
    return _index(evaluate(node.expression_left, checked), evaluate(node.expression_right, checked))


def evaluate(expression: Expression, checked: bool = True) -> Value:
    """The compile-time value of expression; checked: typed arithmetic reverts on overflow
    (Solidity 0.8, outside unchecked blocks) rather than wrap.

    Raise NotConstant when it has none."""
    node = as_any_expression(expression)
    match node:
        case Literal():
            value = _literal(node)
        case Identifier():
            if not isinstance(node.value, Variable):
                raise NotConstant(f"{node} is not a constant")
            value = variable_value(node.value)
        case UnaryOperation() | BinaryOperation():
            value = _operation(node, checked)
        case TupleExpression() | TypeConversion():
            value = _wrapped(node, checked)
        case CallExpression() | MemberAccess() | IndexAccess():
            value = _access(node, checked)
        case (
            AssignmentOperation()
            | ConditionalExpression()
            | ElementaryTypeNameExpression()
            | IndexRangeAccess()
            | NewArray()
            | NewContract()
            | NewElementaryType()
        ):
            raise NotConstant(f"{node} is not a constant expression")
        case _:
            assert_never(node)
    return value


# endregion
