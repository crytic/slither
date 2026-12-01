import operator
from collections.abc import Callable
from fractions import Fraction
from typing import TYPE_CHECKING, Union, cast

from Crypto.Hash import keccak

from slither.core import expressions
from slither.core.expressions import (
    BinaryOperationType,
    Literal,
    UnaryOperationType,
    Identifier,
    BinaryOperation,
    UnaryOperation,
    TupleExpression,
    TypeConversion,
    CallExpression,
    MemberAccess,
    IndexAccess,
)
from slither.core.expressions.elementary_type_name_expression import ElementaryTypeNameExpression
from slither.core.expressions.expression import Expression
from slither.core.expressions.tuple_expression import unparenthesized
from slither.core.variables import Variable
from slither.utils.integer_conversion import convert_string_to_fraction, convert_string_to_int
from slither.visitors.expression.expression import ExpressionVisitor
from slither.core.solidity_types.elementary_type import Byte, ElementaryType, Int, Uint
from slither.core.solidity_types.type import Type

if TYPE_CHECKING:
    from slither.core.declarations import Enum
    from slither.core.declarations.solidity_variables import SolidityFunction


class NotConstant(Exception):
    pass


KEY = "ConstantFolding"

CONSTANT_TYPES_OPERATIONS = (
    Literal
    | BinaryOperation
    | UnaryOperation
    | Identifier
    | TupleExpression
    | TypeConversion
    | MemberAccess
)


# Values stored during the folding
# float: power with a Fraction exponent; str: string and bool literals; bytes: hashes
Operand = bool | int | Fraction | float | str | bytes
# SolidityFunction: called builtin (keccak256, ...)
FoldedValue = Union[Operand, "SolidityFunction"]


def get_val(expression: Expression) -> FoldedValue:
    # Only set_val writes this key: an operand without value (a contract in type(C), a type
    # alias...) is not a constant
    if KEY not in expression.context:
        raise NotConstant
    val = cast("FoldedValue", expression.context[KEY])
    # we delete the item to reduce memory use
    del expression.context[KEY]
    return val


def set_val(expression: Expression, val: FoldedValue) -> None:
    expression.context[KEY] = val


def _literal_value_to_int(value: int | str | bytes) -> int:
    # bytes: folded keccak256
    if isinstance(value, bytes):
        return int.from_bytes(value, "big")
    return convert_string_to_int(value)


def _to_int(value: Operand) -> int:
    """The integer operand of a bitwise operation or a comparison (bool is an int)"""
    if isinstance(value, (int, Fraction, float)):
        return int(value)
    # Ex: a bool literal ("true") or a hash (bytes)
    raise NotConstant


def _modulo(left: int | Fraction, right: int | Fraction) -> int | Fraction:
    """Solidity's `%` on rationals: the sign of the dividend (truncated division), not Python's
    floored one (`-5.2 % 3` is -2.2)"""
    if right == 0:
        raise NotConstant
    return left - right * int(Fraction(left) / Fraction(right))


def _divide(left: int | Fraction, right: int | Fraction) -> int | Fraction:
    # Integer division when the divisor is an int (the result of a shift or bitwise operation)
    return left // right if isinstance(right, int) else left / right


_RATIONAL_OPERATIONS: dict[
    BinaryOperationType, Callable[[int | Fraction, int | Fraction], Operand]
] = {
    BinaryOperationType.POWER: operator.pow,
    BinaryOperationType.MULTIPLICATION: operator.mul,
    BinaryOperationType.DIVISION: _divide,
    BinaryOperationType.MODULO: _modulo,
    BinaryOperationType.ADDITION: operator.add,
    BinaryOperationType.SUBTRACTION: operator.sub,
}

# Operations not supported by Fraction: the operands are converted to int
_INTEGER_OPERATIONS: dict[BinaryOperationType, Callable[[int, int], int | bool]] = {
    BinaryOperationType.LEFT_SHIFT: operator.lshift,
    BinaryOperationType.RIGHT_SHIFT: operator.rshift,
    BinaryOperationType.AND: operator.and_,
    BinaryOperationType.CARET: operator.xor,
    BinaryOperationType.OR: operator.or_,
    BinaryOperationType.LESS: operator.lt,
    BinaryOperationType.LESS_EQUAL: operator.le,
    BinaryOperationType.GREATER: operator.gt,
    BinaryOperationType.GREATER_EQUAL: operator.ge,
    BinaryOperationType.EQUAL: operator.eq,
    BinaryOperationType.NOT_EQUAL: operator.ne,
}


def _fold_rational(
    operation: Callable[[int | Fraction, int | Fraction], Operand], left: Operand, right: Operand
) -> Operand:
    if isinstance(left, (int, Fraction)) and isinstance(right, (int, Fraction)):
        return operation(left, right)
    raise NotConstant


def _fold_binary(operation: BinaryOperationType, left: Operand, right: Operand) -> Operand:
    rational_operation = _RATIONAL_OPERATIONS.get(operation)
    if rational_operation is not None:
        return _fold_rational(rational_operation, left, right)
    integer_operation = _INTEGER_OPERATIONS.get(operation)
    if integer_operation is not None:
        return integer_operation(_to_int(left), _to_int(right))
    # Boolean literals are the strings "true" and "false"
    if operation is BinaryOperationType.ANDAND:
        return left == "true" and right == "true"
    if operation is BinaryOperationType.OROR:
        return left == "true" or right == "true"
    raise NotConstant


def _as_bytes(value: FoldedValue) -> bytes:
    """The bytes of a string (UTF-8) or of a hex literal"""
    if isinstance(value, bytes):
        return value
    return str(value).encode("utf8")


def _fold_builtin_call(name: str, args: list[FoldedValue]) -> FoldedValue:
    if name == "keccak256(bytes)":
        digest = keccak.new(digest_bits=256)
        digest.update(_as_bytes(args[0]))
        return digest.digest()
    if name == "erc7201(string)":
        # Solidity 0.8.35 comptime builtin
        # keccak256(keccak256(id) - 1) & ~0xff
        inner = keccak.new(digest_bits=256)
        inner.update(str(args[0]).encode("utf8"))
        inner_int = int.from_bytes(inner.digest(), "big")
        minus_one = (inner_int - 1) & ((1 << 256) - 1)
        outer = keccak.new(digest_bits=256)
        outer.update(minus_one.to_bytes(32, "big"))
        return int.from_bytes(outer.digest(), "big") & ~0xFF
    raise NotConstant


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


def _type_min_max(type_call: CallExpression, member_name: str) -> int:
    """The value of type(T).min or type(T).max, for an elementary type or an enum"""
    from slither.core.declarations import SolidityFunction

    called = type_call.called
    if not (isinstance(called, Identifier) and called.value == SolidityFunction("type()")):
        raise NotConstant
    assert len(type_call.arguments) == 1
    type_expression = type_call.arguments[0]
    if isinstance(type_expression, ElementaryTypeNameExpression):
        elementary_type = type_expression.type
        assert isinstance(elementary_type, ElementaryType)
        value = elementary_type.max if member_name == "max" else elementary_type.min
        if value is None:
            # bytes and string
            raise NotConstant
        return value
    enum = enum_of_type_argument(type_expression)
    if enum is None:
        raise NotConstant
    return enum.max if member_name == "max" else enum.min


def _fold_conversion(literal: Literal, target: "Type") -> Operand:
    """The value of the explicit conversion of a constant to target: bytesN keep their first N
    bytes, ints wrap to their bits."""
    value = literal.value
    if isinstance(target, ElementaryType) and target.name in ("bytes", "string"):
        return value
    if isinstance(target, ElementaryType) and target.name in Byte:
        size = target.size // 8
        if isinstance(value, str):
            # A string literal: its UTF-8 bytes
            value = value.encode("utf8")
        if isinstance(value, bytes):
            return value[:size].ljust(size, b"\0")
        return (value % (1 << target.size)).to_bytes(size, "big")
    number: int | Fraction = (
        int.from_bytes(value, "big")
        if isinstance(value, bytes)
        else convert_string_to_fraction(literal.converted_value)
    )
    integral = isinstance(number, int) or number.denominator == 1
    if isinstance(target, ElementaryType) and target.name in Int + Uint and integral:
        return _wrap(int(number), target.name in Int, target.size)
    return number


def _wrap(value: int, signed: bool, bits: int) -> int:
    """value in an int of bits bits"""
    value %= 1 << bits
    if signed and value >= 1 << (bits - 1):
        value -= 1 << bits
    return value


class ConstantFolding(ExpressionVisitor):
    """
    Fold a constant expression into a Literal
    Raise NotConstant if the expression is not a supported constant expression
    (supported: CONSTANT_TYPES_OPERATIONS, and some CallExpression)
    """

    def __init__(self, expression: Expression, custom_type: "str | Type") -> None:
        if isinstance(custom_type, str):
            custom_type = ElementaryType(custom_type)
        self._type: Type = custom_type
        super().__init__(expression)

    def result(self) -> "Literal":
        from slither.core.declarations.solidity_variables import SolidityFunction

        value = get_val(self.expression)
        if isinstance(value, SolidityFunction):
            raise NotConstant
        # float: power with a non-integer exponent
        if isinstance(value, (Fraction, float)):
            value = int(value)
        # emulate 256-bit wrapping
        if isinstance(value, int) and not isinstance(value, bool):
            if str(self._type).startswith("uint"):
                value = value & (2**256 - 1)
        return Literal(value, self._type)

    def _post_identifier(self, expression: Identifier) -> None:
        from slither.core.declarations.solidity_variables import SolidityFunction
        from slither.core.declarations.enum import Enum
        from slither.core.solidity_types.type_alias import TypeAlias
        from slither.core.declarations.contract import Contract

        if isinstance(expression.value, Variable):
            set_val(expression, self._constant_variable_value(expression.value))
        elif isinstance(expression.value, SolidityFunction):
            set_val(expression, expression.value)
        else:
            # Enum: We don't want to raise an error for a direct access to an Enum as they can be converted to a constant value
            # We can't handle it here because we don't have the field accessed so we do it in _post_member_access
            # TypeAlias: Support when a .wrap() is done with a constant
            # Contract: Support when a constatn is use from a different contract
            if not isinstance(expression.value, (Enum, TypeAlias, Contract)):
                raise NotConstant

    def _constant_variable_value(self, variable: Variable) -> FoldedValue:
        expr = variable.expression
        if not variable.is_constant or expr is None:
            raise NotConstant
        # assumption that we won't have infinite loop
        # Everything outside of literal
        if not isinstance(expr, Literal):
            expr = ConstantFolding(expr, self._type).result()
        value = expr.converted_value
        # Boolean literals and byte strings are kept as strings, as in _post_literal
        if isinstance(value, str) and str(variable.type) in ("string", "bytes", "bool"):
            return value
        return _literal_value_to_int(value)

    def _post_binary_operation(self, expression: BinaryOperation) -> None:
        from slither.core.declarations.solidity_variables import SolidityFunction

        expression_left = expression.expression_left
        expression_right = expression.expression_right
        if not isinstance(expression_left, CONSTANT_TYPES_OPERATIONS):
            raise NotConstant
        if not isinstance(expression_right, CONSTANT_TYPES_OPERATIONS):
            raise NotConstant
        left = get_val(expression_left)
        right = get_val(expression_right)
        if isinstance(left, SolidityFunction) or isinstance(right, SolidityFunction):
            raise NotConstant
        set_val(expression, _fold_binary(expression.type, left, right))

    def _post_unary_operation(self, expression: UnaryOperation) -> None:
        # Case of uint a = -7; uint[-a] arr;
        if expression.type not in (UnaryOperationType.MINUS_PRE, UnaryOperationType.TILD):
            raise NotConstant
        # The operand's exact value: folding it apart would truncate a rational (-(-5.2 % 3))
        operand = get_val(expression.expression)
        if isinstance(operand, bool) or not isinstance(operand, (int, Fraction)):
            raise NotConstant
        value = Fraction(operand)
        if expression.type is UnaryOperationType.MINUS_PRE:
            set_val(expression, -value)
        elif value.denominator != 1:
            # ~ is defined on integers only
            raise NotConstant
        else:
            # The bitwise negation of a rational integer constant (two's complement)
            set_val(expression, -(value + 1))

    def _post_literal(self, expression: Literal) -> None:
        if str(expression.type) == "bool":
            set_val(expression, expression.converted_value)
        elif str(expression.type) in ("string", "bytes"):
            value = expression.converted_value
            if expression.hex_written and isinstance(value, str):
                # hex"aaeeaa": the bytes aa ee aa, not the text "0xaaeeaa"
                value = bytes.fromhex(value[2:])
            set_val(expression, value)
        else:
            try:
                set_val(expression, convert_string_to_fraction(expression.converted_value))
            except ValueError as e:
                raise NotConstant from e

    def _post_assignement_operation(self, expression: expressions.AssignmentOperation) -> None:
        raise NotConstant

    def _post_call_expression(self, expression: expressions.CallExpression) -> None:
        from slither.core.declarations.solidity_variables import SolidityFunction
        from slither.core.declarations.enum import Enum
        from slither.core.solidity_types import TypeAlias

        if (
            isinstance(expression.called, Identifier)
            and expression.called.value == SolidityFunction("type()")
            and len(expression.arguments) == 1
            and (
                isinstance(expression.arguments[0], ElementaryTypeNameExpression)
                or (
                    isinstance(expression.arguments[0], Identifier)
                    and isinstance(expression.arguments[0].value, Enum)
                )
            )
        ):
            # Returning early to support type(ElemType).max/min or type(MyEnum).max/min
            return
        if (
            isinstance(expression.called, MemberAccess)
            and isinstance(expression.called.expression, Identifier)
            and isinstance(expression.called.expression.value, TypeAlias)
            and expression.called.member_name in ("wrap", "unwrap")
            and len(expression.arguments) == 1
        ):
            # Handle constants in .wrap and .unwrap of user defined type
            set_val(expression, get_val(expression.arguments[0]))
            return

        called = get_val(expression.called)
        args = [get_val(arg) for arg in expression.arguments]
        if not isinstance(called, SolidityFunction):
            raise NotConstant
        set_val(expression, _fold_builtin_call(called.name, args))

    def _post_conditional_expression(self, expression: expressions.ConditionalExpression) -> None:
        raise NotConstant

    def _post_elementary_type_name_expression(
        self, expression: expressions.ElementaryTypeNameExpression
    ) -> None:
        # We don't have to raise an exception to support type(uint112).max or similar
        pass

    def _post_index_access(self, expression: expressions.IndexAccess) -> None:
        # A byte of a constant byte string, as in `b[0]` with `bytes constant b = hex"03"`
        base = get_val(expression.expression_left)
        index = get_val(expression.expression_right)
        if not isinstance(base, str) or not isinstance(index, (int, Fraction)):
            raise NotConstant
        if index != int(index) or not 0 <= index < len(base):
            raise NotConstant
        set_val(expression, ord(base[int(index)]))

    def _post_index_range_access(self, expression: expressions.IndexRangeAccess) -> None:
        raise NotConstant

    def _post_member_access(self, expression: expressions.MemberAccess) -> None:
        from slither.core.declarations import Contract, Enum
        from slither.core.solidity_types import TypeAlias

        accessed = unparenthesized(expression.expression)
        if isinstance(accessed, CallExpression) and expression.member_name in ["min", "max"]:
            set_val(expression, _type_min_max(accessed, expression.member_name))
            return
        accessed_value = accessed.value if isinstance(accessed, Identifier) else None
        if isinstance(accessed_value, Enum):
            # Handle direct access to enum field
            set_val(expression, accessed_value.values.index(expression.member_name))
            return
        if isinstance(accessed_value, TypeAlias):
            # User defined type .wrap call handled in _post_call_expression
            return
        if isinstance(accessed_value, Contract):
            # Handles when a constant is accessed on another contract
            variable = accessed_value.variables_as_dict.get(expression.member_name)
            if variable is not None and variable.is_constant:
                set_val(expression, self._contract_constant_value(variable.expression))
                return
        raise NotConstant

    def _contract_constant_value(self, variable_expression: Expression | None) -> FoldedValue:
        """The value of a constant accessed on another contract (C.X)"""
        if isinstance(variable_expression, MemberAccess):
            self._post_member_access(variable_expression)
            return get_val(variable_expression)
        # If the variable is a Literal we convert its value to int
        if isinstance(variable_expression, Literal):
            return _literal_value_to_int(variable_expression.converted_value)
        # If the variable is a UnaryOperation we need convert its value to int
        # and replacing possible spaces
        if isinstance(variable_expression, UnaryOperation):
            return _literal_value_to_int(str(variable_expression).replace(" ", ""))
        if variable_expression is None:
            raise NotConstant
        # Ex: a BinaryOperation
        folded = ConstantFolding(variable_expression, self._type).result()
        return _literal_value_to_int(folded.converted_value)

    def _post_new_array(self, expression: expressions.NewArray) -> None:
        raise NotConstant

    def _post_new_contract(self, expression: expressions.NewContract) -> None:
        raise NotConstant

    def _post_new_elementary_type(self, expression: expressions.NewElementaryType) -> None:
        raise NotConstant

    def _post_tuple_expression(self, expression: expressions.TupleExpression) -> None:
        if expression.expressions:
            if len(expression.expressions) == 1:
                first_expr = expression.expressions[0]
                if not isinstance(
                    first_expr,
                    (
                        Literal,
                        BinaryOperation,
                        UnaryOperation,
                        Identifier,
                        TupleExpression,
                        TypeConversion,
                    ),
                ):
                    raise NotConstant
                # `(e)` is e, exactly: folding it apart would truncate a rational
                set_val(expression, get_val(first_expr))
                return
        raise NotConstant

    def _post_type_conversion(self, expression: expressions.TypeConversion) -> None:
        expr = expression.expression
        if not isinstance(
            expr,
            (
                Literal,
                BinaryOperation,
                UnaryOperation,
                Identifier,
                TupleExpression,
                TypeConversion,
                CallExpression,
                MemberAccess,
                IndexAccess,
            ),
        ):
            raise NotConstant
        cf = ConstantFolding(expr, self._type)
        expr = cf.result()
        assert isinstance(expr, Literal)
        set_val(expression, _fold_conversion(expr, expression.type))
