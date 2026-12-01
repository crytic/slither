"""The order in which solc evaluates the operands of Solidity expressions.

solc documents the order as unspecified, and its two pipelines differ. Probing with the EVM as
the oracle (solc 0.4.24 to 0.8.39, tests/unit/slithir/interpreter/test_data/evaluation_order)
shows:

- both pipelines evaluate the right-hand side of an assignment before its left-hand side, the
  callee of an external call before its options and its options (in source order) before its
  arguments, and the arguments of calls, tuples, array literals and abi.encode* left to right;
- via-IR evaluates every other operand left to right;
- the legacy code generator evaluates the operands of binary operators right to left, the
  arguments of addmod and mulmod right to left, the indexed arguments of an event right to left
  before the others, named arguments in the order of the parameters, and the arguments of an
  internal call before a callee that computes a value: a function value or the base of an
  attached function (see CallExpression.calls_function_value and attached_function).

SlithIR follows the order only where it matters: when an operand has side effects. Code
without side effects keeps the source order. Which of two operands reverts first is not
modelled.
"""

from typing import assert_never

from slither.core.declarations.event import Event
from slither.core.declarations.function import Function
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations.solidity_variables import SolidityFunction
from slither.core.declarations.structure import Structure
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

WRITING_UNARY = (
    UnaryOperationType.DELETE,
    UnaryOperationType.PLUSPLUS_PRE,
    UnaryOperationType.MINUSMINUS_PRE,
    UnaryOperationType.PLUSPLUS_POST,
    UnaryOperationType.MINUSMINUS_POST,
)

# Builtins that change the state or end the execution
_EFFECTFUL_BUILTINS = ("require(", "assert(", "revert(", "selfdestruct(", "suicide(", "log")

_REVERSED_IN_LEGACY = ("addmod(uint256,uint256,uint256)", "mulmod(uint256,uint256,uint256)")


def _callee_has_effects(called: Expression) -> bool:
    """Whether calling `called` may write state, emit, create or end the execution: anything
    but a pure or view function, a struct constructor or a builtin without effects."""
    if isinstance(called, NewArray | NewElementaryType):
        # Allocates memory only
        return False
    if isinstance(called, MemberAccess):
        # The member's type as solc prints it, as in "function () pure returns (bytes memory)"
        qualifiers = (called.type or "").split(" returns ")[0].split()
        return not ("pure" in qualifiers or "view" in qualifiers)
    value = called.value if isinstance(called, Identifier) else None
    if isinstance(value, SolidityFunction):
        return value.name.startswith(_EFFECTFUL_BUILTINS)
    if isinstance(value, Function):
        return not (value.pure or value.view)
    # A struct constructor has no effect; an event, a custom error, a function pointer or a
    # new contract does
    return not isinstance(value, Structure)


def children(expression: Expression) -> list[Expression]:
    """The operands of an expression (a call's callee, arguments and options)."""
    node = as_any_expression(expression)
    match node:
        case CallExpression():
            options = [node.call_value, node.call_gas, node.call_salt]
            parts = [node.called, *node.arguments, *options]
            return [part for part in parts if part is not None]
        case BinaryOperation() | IndexAccess():
            return list(node.expressions)
        case IndexRangeAccess() | TupleExpression():
            return [part for part in node.expressions if part is not None]
        case ConditionalExpression():
            return [node.if_expression, node.then_expression, node.else_expression]
        case MemberAccess() | TypeConversion() | UnaryOperation():
            return [node.expression]
        # An assignment's operands are handled by the callers (it is a write, then a value)
        case (
            AssignmentOperation()
            | ElementaryTypeNameExpression()
            | Identifier()
            | Literal()
            | NewArray()
            | NewContract()
            | NewElementaryType()
        ):
            return []
        case _:
            assert_never(node)


def has_side_effects(expression: Expression | None, cache: dict[int, bool] | None = None) -> bool:
    """Whether evaluating `expression` may change what another operand evaluates to, or what
    the execution observes: assignments, ++/--, delete, `new` contracts, events and calls of
    functions that are neither pure nor view (reverts are not counted). `cache` memoizes the
    answer per expression across calls."""
    if expression is None:
        return False
    if cache is not None and id(expression) in cache:
        return cache[id(expression)]
    if isinstance(expression, AssignmentOperation | NewContract):
        result = True
    elif isinstance(expression, UnaryOperation) and expression.type in WRITING_UNARY:
        result = True
    elif isinstance(expression, CallExpression) and _callee_has_effects(expression.called):
        result = True
    else:
        result = any(has_side_effects(child, cache) for child in children(expression))
    if cache is not None:
        cache[id(expression)] = result
    return result


def assigns_variables(expression: Expression) -> bool:
    """Whether evaluating `expression` assigns a variable in place: `=`, `++`/`--` or `delete`
    (the only way to change a local variable of the caller)."""
    if isinstance(expression, AssignmentOperation):
        return True
    if isinstance(expression, UnaryOperation) and expression.type in WRITING_UNARY:
        return True
    return any(assigns_variables(child) for child in children(expression))


def binary_operands(expression: BinaryOperation, legacy: bool) -> list[Expression]:
    """The operands of a binary operation in evaluation order."""
    operands = [expression.expression_left, expression.expression_right]
    short_circuit = expression.type in (BinaryOperationType.ANDAND, BinaryOperationType.OROR)
    if legacy and not short_circuit:
        operands.reverse()
    return operands


def _options(expression: CallExpression) -> list[Expression]:
    """{value: .., gas: .., salt: ..} in source order"""
    options = [expression.call_value, expression.call_gas, expression.call_salt]
    present = [option for option in options if option is not None]
    return sorted(present, key=_source_start)


def _source_start(expression: Expression) -> int:
    mapping = expression.source_mapping
    return mapping.start if mapping is not None else 0


def _legacy_arguments(expression: CallExpression) -> list[Expression]:
    arguments = list(expression.arguments)
    names, declared = expression.names, expression.declared_names
    if names is not None and declared is not None:
        # Named arguments take the order of the parameters before any other rule applies
        by_name = dict(zip(names, arguments, strict=True))
        arguments = [by_name[name] for name in declared]
    called = expression.called
    value = called.value if isinstance(called, Identifier) else None
    if isinstance(value, SolidityFunction) and value.name in _REVERSED_IN_LEGACY:
        return arguments[::-1]
    if isinstance(value, Event) and len(value.elems) == len(arguments):
        indexed = [a for a, elem in zip(arguments, value.elems, strict=True) if elem.indexed]
        others = [a for a, elem in zip(arguments, value.elems, strict=True) if not elem.indexed]
        return indexed[::-1] + others
    return arguments


def _internal_callee_value(expression: CallExpression) -> bool:
    """An internal call through a function value, or of an internal library function or free
    function attached with `using for` (an external library function is called with
    DELEGATECALL, its base evaluated first)."""
    if expression.calls_function_value:
        return True
    function = expression.attached_function
    if isinstance(function, FunctionContract):
        return function.visibility in ("internal", "private")
    return function is not None


def call_operands(expression: CallExpression, legacy: bool) -> list[Expression]:
    """The callee, options and arguments of a call in evaluation order."""
    if not legacy:
        return [expression.called, *_options(expression), *expression.arguments]
    arguments = _legacy_arguments(expression)
    if _internal_callee_value(expression):
        # Internal calls take no options
        return [*arguments, expression.called]
    return [expression.called, *_options(expression), *arguments]
