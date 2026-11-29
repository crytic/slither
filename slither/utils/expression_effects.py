"""What evaluating an expression can do, and the order of its operands.

may_revert_or_have_effects decides whether the right operand of `&&` or `||` can be evaluated
unconditionally (kept as an operator) or only when needed (lowered to branches, see
slither/utils/control_flow_lowering.py).
"""

from slither.core.declarations.enum import Enum
from slither.core.expressions.assignment_operation import AssignmentOperation
from slither.core.expressions.binary_operation import BinaryOperation, BinaryOperationType
from slither.core.expressions.call_expression import CallExpression
from slither.core.expressions.conditional_expression import ConditionalExpression
from slither.core.expressions.elementary_type_name_expression import ElementaryTypeNameExpression
from slither.core.expressions.expression import Expression
from slither.core.expressions.identifier import Identifier
from slither.core.expressions.index_access import IndexAccess
from slither.core.expressions.index_range_access import IndexRangeAccess
from slither.core.expressions.literal import Literal
from slither.core.expressions.member_access import MemberAccess
from slither.core.expressions.tuple_expression import TupleExpression
from slither.core.expressions.type_conversion import TypeConversion
from slither.core.expressions.unary_operation import UnaryOperation, UnaryOperationType
from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.mapping_type import MappingType
from slither.core.solidity_types.user_defined_type import UserDefinedType
from slither.core.variables.variable import Variable
from slither.visitors.slithir.evaluation_order import (
    WRITING_UNARY,
    binary_operands,
    call_operands,
    children,
)

# Binary operators that can neither revert nor have side effects on their own
_SAFE_BINARY = (
    BinaryOperationType.LESS,
    BinaryOperationType.GREATER,
    BinaryOperationType.LESS_EQUAL,
    BinaryOperationType.GREATER_EQUAL,
    BinaryOperationType.EQUAL,
    BinaryOperationType.NOT_EQUAL,
    BinaryOperationType.ANDAND,
    BinaryOperationType.OROR,
    BinaryOperationType.AND,
    BinaryOperationType.OR,
    BinaryOperationType.CARET,
    BinaryOperationType.LEFT_SHIFT,
    BinaryOperationType.RIGHT_SHIFT,
    BinaryOperationType.RIGHT_SHIFT_ARITHMETIC,
)

# Arithmetic that reverts on overflow when checked
_CHECKED_BINARY = (
    BinaryOperationType.ADDITION,
    BinaryOperationType.SUBTRACTION,
    BinaryOperationType.MULTIPLICATION,
    BinaryOperationType.POWER,
)

_SAFE_UNARY = (UnaryOperationType.BANG, UnaryOperationType.TILD, UnaryOperationType.PLUS_PRE)


def may_revert_or_have_effects(expression: Expression, checked: bool) -> bool:
    """Whether evaluating `expression` can have a side effect or revert.

    It is False only for reads of variables, literals, member accesses, comparisons, bitwise and
    Boolean operators, shifts, non-checked arithmetic (`checked`: solc >= 0.8.0 outside
    `unchecked`, and Vyper), division and modulo by a non-zero literal, conversions to non-enum
    types and index accesses into mappings or into fixed arrays at a literal index in range.
    Calls of any kind, assignments, `++`/`--`/`delete`, `new`, conditionals, slices, other
    index accesses, enum conversions and checked arithmetic make it True.
    """
    own, operands = _own(expression, checked)
    return own or any(may_revert_or_have_effects(operand, checked) for operand in operands)


def _own(expression: Expression, checked: bool) -> tuple[bool, list[Expression]]:
    """Whether the expression itself (not its operands) may revert or have effects, and its
    operands."""
    if isinstance(expression, Literal | Identifier | ElementaryTypeNameExpression):
        return False, []
    if isinstance(expression, BinaryOperation):
        return _binary_may_revert(expression, checked), list(expression.expressions)
    if isinstance(expression, UnaryOperation):
        if expression.type is UnaryOperationType.MINUS_PRE:
            return checked, [expression.expression]
        return expression.type not in _SAFE_UNARY, [expression.expression]
    if isinstance(expression, MemberAccess):
        return False, [expression.expression]
    if isinstance(expression, TupleExpression):
        return False, [e for e in expression.expressions if e is not None]
    if isinstance(expression, IndexAccess):
        return not _index_cannot_revert(expression), list(expression.expressions)
    if isinstance(expression, TypeConversion):
        target = expression.type
        enum = isinstance(target, UserDefinedType) and isinstance(target.type, Enum)
        return enum, [expression.expression]
    return True, []


def _binary_may_revert(expression: BinaryOperation, checked: bool) -> bool:
    if expression.type in _SAFE_BINARY:
        return False
    if expression.type in _CHECKED_BINARY:
        return checked
    # Division and modulo revert on a zero divisor
    divisor = expression.expressions[1]
    return not (
        isinstance(divisor, Literal)
        and str(divisor.value).isdigit()
        and int(str(divisor.value)) > 0
    )


def _index_cannot_revert(expression: IndexAccess) -> bool:
    """A mapping never reverts; a fixed array does not at a literal index in range."""
    base, index = expression.expressions
    if (base.type_string or "").startswith("mapping("):
        return True
    base_type = (
        base.value.type
        if isinstance(base, Identifier) and isinstance(base.value, Variable)
        else None
    )
    if isinstance(base_type, MappingType):
        return True
    if not (isinstance(base_type, ArrayType) and base_type.is_fixed_array):
        return False
    length = base_type.length_value
    if length is None or not isinstance(index, Literal) or not str(index.value).isdigit():
        return False
    return int(str(index.value)) < int(str(length.value))


def is_constant(expression: Expression) -> bool:
    """A literal or a type, whose value does not depend on when it is evaluated."""
    if isinstance(expression, (Literal, ElementaryTypeNameExpression)):
        return True
    type_string = expression.type_string or ""
    return type_string.startswith(("int_const", "rational_const", "literal_string", "type("))


def ordered_operands(
    expression: Expression, legacy: bool, location: bool = False
) -> list[tuple[Expression, bool]]:
    """The operands of `expression` in evaluation order (of the legacy pipeline or via-IR), each
    with whether it is a location (a target, the base of an index access, a callee) rather than
    a value. A conditional evaluates its condition only, before its branch."""
    if isinstance(expression, AssignmentOperation):
        left, right = expression.expressions
        return [(right, False), (left, True)]
    if isinstance(expression, BinaryOperation):
        return [(operand, False) for operand in binary_operands(expression, legacy)]
    if isinstance(expression, CallExpression):
        called = expression.called
        return [(op, op is called) for op in call_operands(expression, legacy)]
    if isinstance(expression, IndexAccess):
        base, index = expression.expressions
        return [(base, True), (index, False)]
    if isinstance(expression, MemberAccess):
        return [(expression.expression, True)]
    if isinstance(expression, TupleExpression):
        return [(e, location) for e in expression.expressions if e is not None]
    if isinstance(expression, UnaryOperation):
        return [(expression.expression, expression.type in WRITING_UNARY)]
    if isinstance(expression, ConditionalExpression):
        return [(expression.if_expression, False)]
    if isinstance(expression, IndexRangeAccess):
        return [(e, False) for e in expression.expressions]
    return [(child, False) for child in children(expression)]
