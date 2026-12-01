"""The closed set of expression classes, for exhaustive `match` (`case _: assert_never(e)`)"""

from typing import cast

from slither.hir.assignment_operation import AssignmentOperation
from slither.hir.binary_operation import BinaryOperation
from slither.hir.call_expression import CallExpression
from slither.hir.conditional_expression import ConditionalExpression
from slither.hir.elementary_type_name_expression import ElementaryTypeNameExpression
from slither.hir.expression import Expression
from slither.hir.identifier import Identifier
from slither.hir.index_access import IndexAccess
from slither.hir.index_range_access import IndexRangeAccess
from slither.hir.literal import Literal
from slither.hir.member_access import MemberAccess
from slither.hir.new_array import NewArray
from slither.hir.new_contract import NewContract
from slither.hir.new_elementary_type import NewElementaryType
from slither.hir.tuple_expression import TupleExpression
from slither.hir.type_conversion import TypeConversion
from slither.hir.unary_operation import UnaryOperation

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
