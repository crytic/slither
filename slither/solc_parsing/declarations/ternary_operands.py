"""The operands solc evaluates before a ternary that the CFG splits into an if/else.

A ternary inside a larger expression becomes an `if` on its condition followed by one copy of
the expression per branch, so its condition runs before every other operand. The operands solc
evaluates first (in the order of the unit's pipeline, see
slither/visitors/slithir/evaluation_order.py) are computed into variables before the `if`, as in
`v(1) + (c ? a : b)` compiled via-IR, which becomes `t = v(1); if (c) t + a else t + b`.
"""

from itertools import pairwise

from slither.core.expressions.assignment_operation import AssignmentOperation
from slither.core.expressions.binary_operation import BinaryOperation
from slither.core.expressions.call_expression import CallExpression
from slither.core.expressions.conditional_expression import ConditionalExpression
from slither.core.expressions.elementary_type_name_expression import ElementaryTypeNameExpression
from slither.core.expressions.expression import Expression
from slither.core.expressions.identifier import Identifier
from slither.core.expressions.index_access import IndexAccess
from slither.core.expressions.literal import Literal
from slither.core.expressions.member_access import MemberAccess
from slither.core.expressions.tuple_expression import TupleExpression
from slither.core.expressions.type_conversion import TypeConversion
from slither.core.expressions.unary_operation import UnaryOperation
from slither.visitors.slithir.evaluation_order import (
    binary_operands,
    call_operands,
    has_side_effects,
)

# (parent, operand): an operand to compute before the ternary, and the expression holding it
Hoisted = tuple[Expression, Expression]


def _as_ternary(expression: Expression | None) -> ConditionalExpression | None:
    """`c ? a : b` or `(c ? a : b)`"""
    if isinstance(expression, TupleExpression) and len(expression.expressions) == 1:
        expression = expression.expressions[0]
    return expression if isinstance(expression, ConditionalExpression) else None


def _split_order(expression: Expression) -> list[Expression]:
    """The operands in the order SplitTernaryExpression looks for a ternary in."""
    if isinstance(expression, CallExpression):
        options = [expression.call_gas, expression.call_value]
        parts = [expression.called, *options, *expression.arguments]
        return [part for part in parts if part is not None]
    if isinstance(expression, (AssignmentOperation, BinaryOperation, TupleExpression, IndexAccess)):
        return [part for part in expression.expressions if part is not None]
    if isinstance(expression, (TypeConversion, UnaryOperation, MemberAccess)):
        return [expression.expression]
    return []


def ternary_path(expression: Expression) -> list[Expression]:
    """The expressions from `expression` down to the ternary the CFG splits first (the last
    element), or [] without ternary."""
    if _as_ternary(expression) is not None:
        return [expression]
    for operand in _split_order(expression):
        ternary = _as_ternary(operand)
        if ternary is not None:
            return [expression, operand]
        path = ternary_path(operand)
        if path:
            return [expression, *path]
    return []


def _evaluation_order(expression: Expression, legacy: bool) -> list[Expression]:
    if isinstance(expression, AssignmentOperation):
        # The right-hand side first, in both pipelines
        left, right = expression.expressions
        return [right, left]
    if isinstance(expression, BinaryOperation):
        return binary_operands(expression, legacy)
    if isinstance(expression, CallExpression):
        return call_operands(expression, legacy)
    return _split_order(expression)


def _is_constant(expression: Expression) -> bool:
    if isinstance(expression, (Literal, ElementaryTypeNameExpression)):
        return True
    type_string = expression.type_string or ""
    return type_string.startswith(("int_const", "rational_const", "literal_string", "type("))


def _targets(parent: Expression, operand: Expression, location: bool) -> list[Hoisted]:
    """What to compute of `operand` before the ternary: the operand, or for a location (the
    base of an index access or a callee), the values in it."""
    if _is_constant(operand) or (operand.type_string or "").startswith("tuple("):
        return []
    if not location:
        return [(parent, operand)]
    if isinstance(operand, Identifier):
        return []
    if isinstance(operand, IndexAccess):
        base, index = operand.expressions
        return _targets(operand, base, True) + _targets(operand, index, False)
    if isinstance(operand, MemberAccess):
        return _targets(operand, operand.expression, True)
    return [(parent, operand)]


def operands_before_ternary(expression: Expression, legacy: bool) -> list[Hoisted]:
    """The operands of `expression` evaluated before the ternary the CFG splits, when the order
    matters (one of them, or the ternary, has side effects), in evaluation order."""
    path = ternary_path(expression)
    hoisted: list[Hoisted] = []
    for parent, child in pairwise(path):
        order = _evaluation_order(parent, legacy)
        before = order[: next(i for i, operand in enumerate(order) if operand is child)]
        for operand in before:
            location = isinstance(parent, IndexAccess) and operand is parent.expressions[0]
            if isinstance(parent, CallExpression) and operand is parent.called:
                location = True
            hoisted += _targets(parent, operand, location)
    if not hoisted:
        return []
    ternary = path[-1]
    if not (has_side_effects(ternary) or any(has_side_effects(op) for _, op in hoisted)):
        return []
    return hoisted


_OPERAND_FIELDS = ("_expressions", "_arguments", "_expression", "_called", "_value", "_gas")


def replace_operand(parent: Expression, operand: Expression, replacement: Expression) -> None:
    """Replace `operand` (by identity) among the operands of `parent`."""
    for name in _OPERAND_FIELDS:
        value = getattr(parent, name, None)
        if value is operand:
            setattr(parent, name, replacement)
            return
        if isinstance(value, list) and any(item is operand for item in value):
            setattr(parent, name, [replacement if item is operand else item for item in value])
            return
    raise ValueError(f"{operand} is not an operand of {parent}")


def location_of(type_string: str | None) -> str:
    """The data location of a value of a solc type string."""
    if type_string is None or type_string.startswith("function"):
        return "default"
    if type_string.startswith("mapping"):
        return "storage"
    for location in ("storage", "memory", "calldata"):
        if f" {location}" in type_string:
            return location
    return "default"
