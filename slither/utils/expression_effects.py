"""What evaluating an expression can do, and the order of its operands.

may_revert_or_have_effects decides whether the right operand of `&&` or `||` can be evaluated
unconditionally (kept as an operator) or only when needed (lowered to branches, see
slither/utils/control_flow_lowering.py).
"""

from typing import assert_never

from slither.core.expressions.assignment_operation import AssignmentOperation
from slither.core.expressions.binary_operation import BinaryOperation, BinaryOperationType
from slither.core.expressions.call_expression import CallExpression
from slither.core.expressions.conditional_expression import ConditionalExpression
from slither.core.expressions.elementary_type_name_expression import ElementaryTypeNameExpression
from slither.core.expressions.expression import Expression
from slither.core.expressions.identifier import Identifier
from slither.core.expressions.index_access import IndexAccess
from slither.core.expressions.index_range_access import IndexRangeAccess
from slither.core.expressions.kinds import as_any_expression
from slither.core.expressions.literal import Literal
from slither.core.expressions.member_access import MemberAccess
from slither.core.expressions.new_array import NewArray
from slither.core.expressions.new_contract import NewContract
from slither.core.expressions.new_elementary_type import NewElementaryType
from slither.core.expressions.tuple_expression import TupleExpression
from slither.core.expressions.type_conversion import TypeConversion
from slither.core.expressions.unary_operation import UnaryOperation, UnaryOperationType
from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.mapping_type import MappingType
from slither.core.solidity_types.user_defined_type import EnumType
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
    node = as_any_expression(expression)
    match node:
        case Literal() | Identifier() | ElementaryTypeNameExpression():
            return False, []
        case BinaryOperation():
            return _binary_may_revert(node, checked), [node.expression_left, node.expression_right]
        case UnaryOperation():
            if node.type is UnaryOperationType.MINUS_PRE:
                return checked, [node.expression]
            return node.type not in _SAFE_UNARY, [node.expression]
        case MemberAccess():
            return False, [node.expression]
        case TupleExpression():
            return False, [e for e in node.expressions if e is not None]
        case IndexAccess():
            return not _index_cannot_revert(node), [node.expression_left, node.expression_right]
        case TypeConversion():
            return isinstance(node.type, EnumType), [node.expression]
        case (
            AssignmentOperation()
            | CallExpression()
            | ConditionalExpression()
            | IndexRangeAccess()
            | NewArray()
            | NewContract()
            | NewElementaryType()
        ):
            return True, []
        case _:
            assert_never(node)


def _binary_may_revert(expression: BinaryOperation, checked: bool) -> bool:
    if expression.type in _SAFE_BINARY:
        return False
    if expression.type in _CHECKED_BINARY:
        return checked
    # Division and modulo revert on a zero divisor
    divisor = expression.expression_right
    return not (
        isinstance(divisor, Literal)
        and str(divisor.value).isdigit()
        and int(str(divisor.value)) > 0
    )


def _index_cannot_revert(expression: IndexAccess) -> bool:
    """A mapping never reverts; a fixed array does not at a literal index in range."""
    base, index = expression.expression_left, expression.expression_right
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
    node = as_any_expression(expression)
    match node:
        case AssignmentOperation():
            left, right = node.expression_left, node.expression_right
            return [(right, False), (left, True)]
        case BinaryOperation():
            return [(operand, False) for operand in binary_operands(node, legacy)]
        case CallExpression():
            called = node.called
            return [(op, op is called) for op in call_operands(node, legacy)]
        case IndexAccess():
            base, index = node.expression_left, node.expression_right
            return [(base, True), (index, False)]
        case MemberAccess():
            return [(node.expression, True)]
        case TupleExpression():
            return [(e, location) for e in node.expressions if e is not None]
        case UnaryOperation():
            return [(node.expression, node.type in WRITING_UNARY)]
        case ConditionalExpression():
            return [(node.if_expression, False)]
        case IndexRangeAccess():
            return [(e, False) for e in node.expressions]
        case (
            Literal()
            | Identifier()
            | ElementaryTypeNameExpression()
            | NewArray()
            | NewContract()
            | NewElementaryType()
            | TypeConversion()
        ):
            return [(child, False) for child in children(node)]
        case _:
            assert_never(node)
