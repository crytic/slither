"""The closed set of expression classes, for exhaustive `match` (`case _: assert_never(e)`)"""

from typing import cast

from slither.core.expressions.assignment_operation import AssignmentOperation
from slither.core.expressions.binary_operation import BinaryOperation
from slither.core.expressions.call_expression import CallExpression
from slither.core.expressions.conditional_expression import ConditionalExpression
from slither.core.expressions.elementary_type_name_expression import ElementaryTypeNameExpression
from slither.core.expressions.expression import Expression
from slither.core.expressions.identifier import Identifier
from slither.core.expressions.index_access import IndexAccess
from slither.core.expressions.index_range_access import IndexRangeAccess
from slither.core.expressions.literal import Literal
from slither.core.expressions.member_access import MemberAccess
from slither.core.expressions.new_array import NewArray
from slither.core.expressions.new_contract import NewContract
from slither.core.expressions.new_elementary_type import NewElementaryType
from slither.core.expressions.tuple_expression import TupleExpression
from slither.core.expressions.type_conversion import TypeConversion
from slither.core.expressions.unary_operation import UnaryOperation

# SuperCallExpression and VyperCall are CallExpressions; SelfIdentifier and SuperIdentifier are Identifiers
AnyExpression = (
    AssignmentOperation
    | BinaryOperation
    | CallExpression
    | ConditionalExpression
    | ElementaryTypeNameExpression
    | Identifier
    | IndexAccess
    | IndexRangeAccess
    | Literal
    | MemberAccess
    | NewArray
    | NewContract
    | NewElementaryType
    | TupleExpression
    | TypeConversion
    | UnaryOperation
)


def as_any_expression(expression: Expression) -> AnyExpression:
    """expression as one of the expression classes (no check at run time: a `match` over it
    ends with `assert_never`, which raises on any other class)"""
    return cast("AnyExpression", expression)
