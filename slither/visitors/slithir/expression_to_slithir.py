import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, assert_never

from slither.core import expressions
from slither.core.declarations import (
    Function,
    SolidityVariable,
    SolidityVariableComposed,
    SolidityFunction,
    Contract,
    Enum,
    Event,
    Structure,
)
from slither.core.declarations.custom_error import CustomError
from slither.core.declarations.function_contract import FunctionContract
from slither.core.expressions import (
    AssignmentOperation,
    AssignmentOperationType,
    UnaryOperationType,
    BinaryOperationType,
    ElementaryTypeNameExpression,
    CallExpression,
    Identifier,
    MemberAccess,
    ConditionalExpression,
    NewElementaryType,
    as_any_expression,
)
from slither.core.expressions.type_conversion import TypeConversion as TypeConversionExpression
from slither.core.expressions.binary_operation import BinaryOperation
from slither.core.expressions.expression import Expression
from slither.core.expressions.index_access import IndexAccess
from slither.core.expressions.index_range_access import IndexRangeAccess
from slither.core.expressions.literal import Literal
from slither.core.expressions.new_array import NewArray
from slither.core.expressions.new_contract import NewContract
from slither.core.expressions.tuple_expression import TupleExpression, unparenthesized
from slither.core.expressions.unary_operation import UnaryOperation
from slither.core.solidity_types import (
    ArrayType,
    ElementaryType,
    FunctionType,
    TypeAlias,
    ContractType,
    EnumType,
    StructureType,
    UserDefinedType,
)
from slither.core.solidity_types.type import Type
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.local_variable_init_from_tuple import (
    LocalVariableInitFromTuple,
)
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.slithir.exceptions import SlithIRError

from slither.slithir.operations import (
    Origin,
    Assignment,
    Binary,
    BinaryType,
    Delete,
    Index,
    IndexRange,
    InitArray,
    InternalCall,
    Member,
    TypeConversion,
    Unary,
    UnaryType,
    Unpack,
    Return,
    SolidityCall,
    Operation,
)
from slither.slithir.tmp_operations.argument import Argument
from slither.slithir.tmp_operations.tmp_call import TmpCall
from slither.slithir.tmp_operations.tmp_new_array import TmpNewArray
from slither.slithir.tmp_operations.tmp_new_contract import TmpNewContract
from slither.slithir.tmp_operations.tmp_new_elementary_type import TmpNewElementaryType
from slither.analyses.constant_evaluation import (
    ByteString,
    NotConstant,
    Rational,
    enum_of_type_argument,
    evaluate,
    keccak256,
)
from slither.core.cfg.scope import Scope
from slither.utils.expression_effects import may_revert_or_have_effects
from slither.visitors.slithir.evaluation_order import (
    binary_operands,
    assigns_variables,
    call_operands,
    has_side_effects,
)
from slither.slithir.variables import (
    Constant,
    ReferenceVariable,
    TemporaryVariable,
    TupleVariable,
)
from slither.visitors.expression.expression import ExpressionVisitor
from slither.slithir.utils.utils import RVALUE, is_valid_rvalue

if TYPE_CHECKING:
    from slither.core.cfg.node import Node

logger = logging.getLogger("VISTIOR:ExpressionToSlithIR")

key = "expressionToSlithIR"


def get(expression: Expression) -> Any:
    val = expression.context[key]
    # we delete the item to reduce memory use
    del expression.context[key]
    return val


def set_val(expression: Expression, val: Any) -> None:
    expression.context[key] = val


_binary_to_binary = {
    BinaryOperationType.POWER: BinaryType.POWER,
    BinaryOperationType.MULTIPLICATION: BinaryType.MULTIPLICATION,
    BinaryOperationType.DIVISION: BinaryType.DIVISION,
    BinaryOperationType.MODULO: BinaryType.MODULO,
    BinaryOperationType.ADDITION: BinaryType.ADDITION,
    BinaryOperationType.SUBTRACTION: BinaryType.SUBTRACTION,
    BinaryOperationType.LEFT_SHIFT: BinaryType.LEFT_SHIFT,
    BinaryOperationType.RIGHT_SHIFT: BinaryType.RIGHT_SHIFT,
    BinaryOperationType.AND: BinaryType.AND,
    BinaryOperationType.CARET: BinaryType.CARET,
    BinaryOperationType.OR: BinaryType.OR,
    BinaryOperationType.LESS: BinaryType.LESS,
    BinaryOperationType.GREATER: BinaryType.GREATER,
    BinaryOperationType.LESS_EQUAL: BinaryType.LESS_EQUAL,
    BinaryOperationType.GREATER_EQUAL: BinaryType.GREATER_EQUAL,
    BinaryOperationType.EQUAL: BinaryType.EQUAL,
    BinaryOperationType.NOT_EQUAL: BinaryType.NOT_EQUAL,
    BinaryOperationType.ANDAND: BinaryType.ANDAND,
    BinaryOperationType.OROR: BinaryType.OROR,
}


_unary_to_unary = {
    UnaryOperationType.BANG: UnaryType.BANG,
    UnaryOperationType.TILD: UnaryType.TILD,
}


_signed_to_unsigned = {
    BinaryOperationType.DIVISION_SIGNED: BinaryType.DIVISION,
    BinaryOperationType.MODULO_SIGNED: BinaryType.MODULO,
    BinaryOperationType.LESS_SIGNED: BinaryType.LESS,
    BinaryOperationType.GREATER_SIGNED: BinaryType.GREATER,
    BinaryOperationType.RIGHT_SHIFT_ARITHMETIC: BinaryType.RIGHT_SHIFT,
}


_compound_to_binary = {
    AssignmentOperationType.ASSIGN_OR: BinaryType.OR,
    AssignmentOperationType.ASSIGN_CARET: BinaryType.CARET,
    AssignmentOperationType.ASSIGN_AND: BinaryType.AND,
    AssignmentOperationType.ASSIGN_LEFT_SHIFT: BinaryType.LEFT_SHIFT,
    AssignmentOperationType.ASSIGN_RIGHT_SHIFT: BinaryType.RIGHT_SHIFT,
    AssignmentOperationType.ASSIGN_ADDITION: BinaryType.ADDITION,
    AssignmentOperationType.ASSIGN_SUBTRACTION: BinaryType.SUBTRACTION,
    AssignmentOperationType.ASSIGN_MULTIPLICATION: BinaryType.MULTIPLICATION,
    AssignmentOperationType.ASSIGN_DIVISION: BinaryType.DIVISION,
    AssignmentOperationType.ASSIGN_MODULO: BinaryType.MODULO,
}


def convert_assignment(
    left: LocalVariable | StateVariable | ReferenceVariable,
    right: LocalVariable | StateVariable | ReferenceVariable,
    t: AssignmentOperationType | None,
    return_type: Type | list[Type] | Function | str | None,
) -> Binary | Assignment:
    if t is AssignmentOperationType.ASSIGN:
        return Assignment(left, right, return_type)
    if t is None or t not in _compound_to_binary:
        raise SlithIRError("Missing type during assignment conversion")
    operation = Binary(left, left, right, _compound_to_binary[t])
    operation.assignment_operator = str(t)
    return operation


# Literal-only arithmetic is evaluated by solc on rationals, as a whole (`-5.2 % 3` is -2.2,
# `(1 << 256) - 1` does not overflow)
_FOLDED_LITERAL_OPERATIONS = (
    BinaryOperationType.ADDITION,
    BinaryOperationType.SUBTRACTION,
    BinaryOperationType.MULTIPLICATION,
    BinaryOperationType.DIVISION,
    BinaryOperationType.MODULO,
    BinaryOperationType.POWER,
    BinaryOperationType.LEFT_SHIFT,
    BinaryOperationType.RIGHT_SHIFT,
    BinaryOperationType.AND,
    BinaryOperationType.OR,
    BinaryOperationType.CARET,
)

_HASHES = ("keccak256(bytes)", "keccak256()")

_FOLDED_LITERAL_UNARY = (UnaryOperationType.MINUS_PRE, UnaryOperationType.TILD)


def _foldable_operands(expression: Expression) -> list[Expression | None] | None:
    """The operands of an operation folded on literals, None for any other expression."""
    node = as_any_expression(expression)
    match node:
        case UnaryOperation():
            is_folded = node.type in _FOLDED_LITERAL_UNARY
            return [node.expression] if is_folded else None
        case BinaryOperation():
            is_folded = node.type in _FOLDED_LITERAL_OPERATIONS
            return list(node.expressions) if is_folded else None
        case TupleExpression():
            return list(node.expressions) if len(node.expressions) == 1 else None
        case (
            AssignmentOperation()
            | CallExpression()
            | ConditionalExpression()
            | ElementaryTypeNameExpression()
            | Identifier()
            | IndexAccess()
            | IndexRangeAccess()
            | Literal()
            | MemberAccess()
            | NewArray()
            | NewContract()
            | NewElementaryType()
            | TypeConversionExpression()
        ):
            return None
        case _:
            assert_never(node)


def _type_from_common_type(operation: Binary, expression: BinaryOperation) -> None:
    """Type an arithmetic or bitwise result with the operand type solc reports.

    The operand types alone are ambiguous before type propagation: `a + d` with a uint128 and
    d a uint256 is a uint256, which `using L for uint256` lookups on the result rely on.
    """
    common_type = expression.common_type
    lvalue = operation.lvalue
    if common_type is None:
        return
    if BinaryType.return_bool(operation.type) or BinaryType.keeps_left_type(operation.type):
        return
    lvalue.set_type(common_type)


def _is_literal_expression(expression: Expression) -> bool:
    """True for a Solidity rational constant: number literals combined only by the folded
    operations (arithmetic, `%`, unary `-` and `~`), as solc evaluates them on rationals."""
    if isinstance(expression, Literal):
        return str(expression.type) not in ("bool", "string")
    operands = _foldable_operands(expression)
    return operands is not None and all(
        operand is not None and _is_literal_expression(operand) for operand in operands
    )


def _is_negated_constant(expression: Expression) -> bool:
    """`-5`, `-(1 + 2)`: a negated literal-only expression without `~` (a bitwise negation is on
    words outside Solidity)"""
    if not (
        isinstance(expression, UnaryOperation) and expression.type is UnaryOperationType.MINUS_PRE
    ):
        return False
    return not _has_bitwise_negation(expression)


def _has_bitwise_negation(expression: Expression) -> bool:
    if isinstance(expression, UnaryOperation) and expression.type is UnaryOperationType.TILD:
        return True
    operands = _foldable_operands(expression) or []
    return any(o is not None and _has_bitwise_negation(o) for o in operands)


def _fold_literal_expression(expression: Expression) -> Constant | None:
    """A literal-only expression is a rational constant: `-5` is not `0 - 5` in uint256, and
    `2**256 - 1` does not overflow. None when it is not an integer (solc rejects it)."""
    try:
        value = evaluate(expression)
    except NotConstant:
        return None
    if not isinstance(value, Rational) or value.value.denominator != 1:
        return None
    number = value.value.numerator
    constant_type = ElementaryType("int256" if number < 0 else "uint256")
    return Constant(str(number), constant_type, original_value=_literal_text(expression))


def _hashed_literal(expression: CallExpression) -> Expression | None:
    """The argument of `keccak256("..")`, `keccak256(hex"..")` or `keccak256(bytes(".."))`"""
    called = expression.called
    if not (isinstance(called, Identifier) and isinstance(called.value, SolidityFunction)):
        return None
    if called.value.name not in _HASHES or len(expression.arguments) != 1:
        return None
    [argument] = expression.arguments
    literal = argument
    if isinstance(argument, TypeConversionExpression):
        literal = argument.expression
        if str(argument.type) not in ("bytes", "string"):
            return None
    if isinstance(literal, Literal) and str(literal.type) in ("string", "bytes"):
        return argument
    return None


def _fold_hash(expression: CallExpression) -> Constant | None:
    """keccak256 of a string or bytes literal: the hash, the call kept as its origin, from which
    Constant.hash_preimage gives the literal back (crytic/slither#1512)"""
    argument = _hashed_literal(expression)
    if argument is None:
        return None
    value = evaluate(argument)
    assert isinstance(value, ByteString)
    digest = "0x" + keccak256(value.value).hex()
    return Constant(digest, ElementaryType("bytes32"), original_value=f"keccak256({argument})")


def _literal_text(expression: Expression) -> str:
    """The literals of a literal-only expression as written (`1 ether + 10`)."""
    node = as_any_expression(expression)
    match node:
        case Literal():
            subdenomination = node.subdenomination
            if subdenomination is not None and subdenomination != "":
                return f"{node.value} {subdenomination}"
            return str(node.value)
        case UnaryOperation():
            return f"{node.type}{_literal_text(node.expression)}"
        case BinaryOperation():
            left, right = node.expressions
            return f"{_literal_text(left)} {node.type} {_literal_text(right)}"
        case TupleExpression():
            # A literal-only tuple has a single component
            [inner] = node.expressions
            assert inner is not None
            return f"({_literal_text(inner)})"
        case (
            AssignmentOperation()
            | CallExpression()
            | ConditionalExpression()
            | ElementaryTypeNameExpression()
            | Identifier()
            | IndexAccess()
            | IndexRangeAccess()
            | MemberAccess()
            | NewArray()
            | NewContract()
            | NewElementaryType()
            | TypeConversionExpression()
        ):
            return str(node)
        case _:
            assert_never(node)


def _is_value_type(t: Any) -> bool:
    if isinstance(t, ElementaryType):
        return t.name not in ("string", "bytes")
    if isinstance(t, (ContractType, EnumType)):
        return True
    return isinstance(t, TypeAlias)


def _may_change(value: Any, assignments: bool) -> bool:
    """Whether a later side effect may change what reading `value` gives (a value type).
    A call cannot change a local variable of its caller: only `assignments` in the expression
    can."""
    if isinstance(value, StateVariable) and (value.is_constant or value.is_immutable):
        return False
    if isinstance(value, LocalVariable) and not assignments:
        return False
    if not isinstance(value, (LocalVariable, StateVariable, ReferenceVariable)):
        return False
    return _is_value_type(value.type)


def _location(target: Any) -> Any:
    return target.points_to_origin if isinstance(target, ReferenceVariable) else target


def _targets_may_alias(targets: list[Any]) -> bool:
    """Whether two targets of a tuple assignment may be the same location: the same variable,
    or references into the same variable."""
    locations = [_location(target) for target in targets if target is not None]
    return any(a is b for i, a in enumerate(locations) for b in locations[i + 1 :])


def _is_storage_reference(value: Any) -> bool:
    """Whether value is a storage array, struct, bytes or string, read through a storage
    pointer when it is assigned: its components are copied then, not when evaluated"""
    if not isinstance(value, Variable) or value.type is None or _is_value_type(value.type):
        return False
    location = _location(value)
    if isinstance(location, StateVariable):
        return not (location.is_constant or location.is_immutable)
    return isinstance(location, LocalVariable) and location.is_storage


def _stored_right_to_left(targets: list[Any]) -> bool:
    """Whether the store order of a tuple assignment shows. solc stores the components right
    to left: it shows when two targets may alias (`(y, y) = (1, 2)` leaves y = 1), and when a
    storage target is copied from a storage reference another component writes (after
    `(xs, ys) = (ys, xs)` on storage arrays, both hold the old xs)"""
    return _targets_may_alias(targets) or any(_is_storage_reference(t) for t in targets)


def _may_be_overwritten(value: Any, earlier_targets: list[Any]) -> bool:
    """True if assigning earlier_targets may change value: the same variable, or a reference
    (which may point to what a target writes)"""
    if value is None or all(target is None for target in earlier_targets):
        return False
    return isinstance(value, ReferenceVariable) or any(t is value for t in earlier_targets)


def may_change_state(expression: Expression | None) -> bool:
    """True if evaluating `expression` may write a variable: it makes a call or an assignment."""
    if expression is None:
        return False
    if isinstance(expression, AssignmentOperation):
        return True
    if isinstance(expression, CallExpression):
        called = expression.called
        is_builtin = isinstance(called, Identifier) and isinstance(called.value, SolidityFunction)
        if not is_builtin or called.value.name.startswith(_WRITING_BUILTINS):
            return True
        return any(may_change_state(argument) for argument in expression.arguments)
    return any(may_change_state(child) for child in _children(expression))


# The declarations of a contract that a member access `C.X` denotes, as types or errors
_TYPE_MEMBERS = (Structure, Enum, TypeAlias, CustomError)

# Builtins that may write state (directly, or through the code they call or create)
_WRITING_BUILTINS = ("raw_call", "send", "selfdestruct", "raw_create", "create_", "call(")


def _children(expression: Expression) -> list[Expression | None]:
    """The operands may_change_state looks into (a call's arguments are handled by it)"""
    node = as_any_expression(expression)
    match node:
        case TupleExpression() | BinaryOperation() | ConditionalExpression():
            return list(node.expressions)
        case UnaryOperation() | MemberAccess() | TypeConversionExpression():
            return [node.expression]
        case IndexAccess():
            return [node.expression_left, node.expression_right]
        case (
            AssignmentOperation()
            | CallExpression()
            | ElementaryTypeNameExpression()
            | Identifier()
            | IndexRangeAccess()
            | Literal()
            | NewArray()
            | NewContract()
            | NewElementaryType()
        ):
            return []
        case _:
            assert_never(node)


@dataclass(frozen=True)
class _Creation:
    """The creation function of a contract (`new C`), and whether `.value(v)` bound wei to it"""

    contract_type: UserDefinedType
    value_bound: bool


def _callable_value(expression: Expression | None) -> Event | _Creation | None:
    """What an event or a contract creation function given as a value calls (`E`, `new C`,
    `(new C).value(v)`, or a local holding one).

    solc < 0.5 stores such values in `var` locals. solc takes their callee from the type, which
    `var` infers from the initializer: after `var x = E; x = F;`, `x(1)` emits E. At runtime,
    the value is nothing but the wei bound by `.value(v)`."""
    if expression is not None:
        expression = unparenthesized(expression)
    if isinstance(expression, Identifier):
        if isinstance(expression.value, Event):
            return expression.value
        return _callable_local(expression.value)
    if isinstance(expression, NewContract):
        return _Creation(expression.contract_type, value_bound=False)
    if isinstance(expression, CallExpression):
        called = expression.called
        if isinstance(called, MemberAccess) and called.member_name == "value":
            inner = _callable_value(called.expression)
            if isinstance(inner, _Creation):
                return _Creation(inner.contract_type, value_bound=True)
    return None


def _callable_local(value: object) -> Event | _Creation | None:
    """What a local holding an event or a creation function calls (see _callable_value)"""
    if not isinstance(value, LocalVariable) or not isinstance(value.type, FunctionType):
        return None
    return _callable_value(value.expression)


def _assigned_callable(expression: AssignmentOperation) -> Event | _Creation | None:
    left = expression.expression_left
    return _callable_local(left.value) if isinstance(left, Identifier) else None


class ExpressionToSlithIR(ExpressionVisitor):
    def __init__(self, expression: Expression, node: "Node") -> None:
        from slither.core.cfg.node import NodeType

        self._expression = expression
        self._node = node
        self._result: list[Operation] = []
        # Solidity operands are evaluated in the order of solc's pipeline (Yul has its own)
        compilation_unit = node.function.compilation_unit
        self._ordered = compilation_unit.is_solidity and not node.is_yul
        self._legacy = compilation_unit.legacy_codegen
        # Whether arithmetic reverts on overflow here (which operand reverts first shows)
        scope = node.scope
        self._checked = (
            compilation_unit.is_solidity
            and compilation_unit.solc_at_least(0, 8)
            and (not isinstance(scope, Scope) or scope.is_checked)
        )
        self._effects: dict[int, bool] = {}
        # Tuples of assignment targets, whose components are locations, not values
        self._target_tuples: set[int] = set()
        # Solidity evaluates literal-only arithmetic on rationals; Vyper has no such literals,
        # and Yul computes on 256-bit words (exp(256, 0x8000) is 0)
        scope = node.scope
        in_yul = isinstance(scope, Scope) and scope.is_yul
        self._in_yul = in_yul
        self._folds_literal_arithmetic = node.function.compilation_unit.is_solidity and not in_yul
        self._folded_constants: dict[int, Constant | None] = {}
        self._copies_operands = node.function.compilation_unit.is_vyper
        self._visit_expression(self.expression)
        if node.type == NodeType.RETURN:
            r = Return(get(self.expression))
            r.set_expression(expression)
            self._result.append(r)
        for ir in self._result:
            ir.set_node(node)

    def result(self) -> list[Operation]:
        return self._result

    def _visit_vyper_call(self, expression: CallExpression) -> None:
        called = expression.called
        if isinstance(called, MemberAccess):
            if called.member_name == "append":
                # Vyper evaluates the appended value before the array when they may overlap
                # (`rows[1].append(rows.pop()[0])` checks the index after the pop); the order
                # is not observable otherwise
                self._visit_operands(expression.arguments)
                self._visit_expression(called)
                return
        self._visit_expression(called)
        self._visit_operands(expression.arguments)
        for option in (expression.call_value, expression.call_gas, expression.call_salt):
            self._visit_expression(option)
        self._visit_expression(expression.default_return_value)

    def _visit_operands(self, operands: list[Expression | None] | list[Expression]) -> None:
        """Visit operands left to right. Vyper reads a variable operand when it evaluates it:
        `return self.a, self.a.pop()` returns `self.a` as it was before the pop, so an operand
        that a later operand may change (through a call) is copied once evaluated."""
        for index, operand in enumerate(operands):
            if operand is None:
                continue
            self._visit_expression(operand)
            if self._copies_operands and any(may_change_state(o) for o in operands[index + 1 :]):
                self._copy_operand(operand)

    def _copy_operand(self, operand: Expression) -> None:
        value = operand.context.get(key)
        if isinstance(value, TemporaryVariable) or not isinstance(value, Variable):
            return
        copy = TemporaryVariable(self._node)
        operation = Assignment(copy, value, value.type)
        operation.set_expression(operand)
        self._result.append(operation)
        set_val(operand, copy)

    def _visit_assignement_operation(self, expression: AssignmentOperation) -> None:
        assigned = _assigned_callable(expression)
        if assigned is not None:
            self._assign_callable(expression, assigned)
            return
        # solc (legacy and via-IR) evaluates the right-hand side before the left-hand side:
        # in `a[i()] = v()`, `v()` runs before `i()`
        right, left = expression.expression_right, expression.expression_left
        self._visit_expression(right)
        if self._ordered and has_side_effects(left, self._effects):
            # The target's indices run after the value is read: `(a[f()], t) = (t, ..)` stores
            # the value of t before f writes it
            self._snapshot_value(right, assigns_variables(left))
        self._mark_target_tuples(left)
        self._visit_expression(left)

    def _assign_callable(
        self, expression: AssignmentOperation, assigned: Event | _Creation
    ) -> None:
        """Assign an event or a creation function to a local: only the wei that `.value(v)`
        binds is stored (see _callable_value)"""
        local = expression.expression_left
        assert isinstance(local, Identifier) and isinstance(local.value, LocalVariable)
        set_val(expression, local.value)
        if isinstance(assigned, Event) or not assigned.value_bound:
            return
        wei = self._bound_wei(expression.expression_right)
        operation = Assignment(local.value, wei, ElementaryType("uint256"))
        operation.set_expression(expression)
        self._result.append(operation)

    def _bound_wei(self, expression: Expression | None) -> RVALUE:
        """The wei bound to a creation function: `v` of `(new C).value(v)`, or what a local
        holding a value-bound creation function stores"""
        if isinstance(expression, TupleExpression):
            return self._bound_wei(expression.expressions[0])
        if isinstance(expression, Identifier):
            assert isinstance(expression.value, LocalVariable), expression
            return expression.value
        assert isinstance(expression, CallExpression), expression
        self._visit_expression(expression.arguments[0])
        wei = get(expression.arguments[0])
        assert isinstance(wei, RVALUE), wei
        return wei

    def _mark_target_tuples(self, target: Expression) -> None:
        if isinstance(target, TupleExpression):
            self._target_tuples.add(id(target))
            for component in target.expressions:
                if component is not None:
                    self._mark_target_tuples(component)

    def _visit_tuple_expression(self, expression: TupleExpression) -> None:
        if self._copies_operands:
            self._visit_operands(expression.expressions)
            return
        components = [e for e in expression.expressions if e is not None]
        if id(expression) in self._target_tuples or not self._visit_in_order(components, None):
            super()._visit_tuple_expression(expression)

    def _snapshot_value(self, expression: Expression, assignments: bool) -> None:
        """Copy the value of `expression` (each component of a tuple) if it may change."""
        value = get(expression)
        values = value if isinstance(value, list) else [value]
        copies = [
            self._copy(item, expression) if _may_change(item, assignments) else item
            for item in values
        ]
        set_val(expression, copies if isinstance(value, list) else copies[0])

    def _copy(self, value: Any, expression: Expression) -> TemporaryVariable:
        snapshot = TemporaryVariable(self._node)
        snapshot.set_type(value.type)
        operation = Assignment(snapshot, value, value.type)
        operation.set_expression(expression)
        self._result.append(operation)
        return snapshot

    def _folded(self, expression: Expression) -> Constant | None:
        """The constant a literal-only expression is folded to, as a whole: its literals, such
        as 1e100 in `(-1) ** 1e100`, need not fit in a uint256. A negative literal is folded in
        every language, arithmetic on literals and hashes of literals only in Solidity outside
        assembly."""
        key = id(expression)
        if key not in self._folded_constants:
            self._folded_constants[key] = self._fold(expression)
        return self._folded_constants[key]

    def _fold(self, expression: Expression) -> Constant | None:
        if isinstance(expression, CallExpression):
            return _fold_hash(expression) if self._folds_literal_arithmetic else None
        if not _is_literal_expression(expression):
            return None
        if self._folds_literal_arithmetic or _is_negated_constant(expression):
            return _fold_literal_expression(expression)
        return None

    def _folds(self, expression: Expression) -> bool:
        return self._folded(expression) is not None

    def _visit_unary_operation(self, expression: UnaryOperation) -> None:
        if not self._folds(expression):
            super()._visit_unary_operation(expression)

    def _visit_binary_operation(self, expression: BinaryOperation) -> None:
        if self._folds(expression):
            return
        operands = binary_operands(expression, self._legacy)
        if not self._visit_in_order(operands, None):
            super()._visit_binary_operation(expression)

    def _visit_call_expression(self, expression: CallExpression) -> None:
        if self._folds(expression):
            return
        if expression.binds_option:
            # The function value, as SlithIR has no function values with options
            called = expression.called
            assert isinstance(called, MemberAccess)
            self._visit_expression(called.expression)
            self._visit_operands(expression.arguments)
            return
        if self._copies_operands:
            self._visit_vyper_call(expression)
            return
        operands = call_operands(expression, self._legacy)
        if not self._visit_in_order(operands, expression.called):
            super()._visit_call_expression(expression)

    def _visit_in_order(self, operands: list[Expression], callee: Expression | None) -> bool:
        """Visit the operands in evaluation order when one has side effects, or (legacy code
        generator) when several can revert, the first one deciding the revert data (and return
        True).

        A value read before a side effect is copied, as in `x + f()` where f writes x; for the
        callee, the base of a member access is, as in `c.g(f())` where f writes c.
        """
        if not self._ordered:
            return False
        effects = [has_side_effects(operand, self._effects) for operand in operands]
        if not any(effects) and not self._reverts_in_order(operands):
            return False
        for index, operand in enumerate(operands):
            later = operands[index + 1 :]
            later_effects = any(effects[index + 1 :])
            assignments = later_effects and any(assigns_variables(e) for e in later)
            if operand is callee and isinstance(operand, MemberAccess) and later_effects:
                self._pre_member_access(operand)
                self._visit_expression(operand.expression)
                self._snapshot(operand.expression, assignments)
                self._post_member_access(operand)
                continue
            self._visit_expression(operand)
            if later_effects and operand is not callee:
                self._snapshot(operand, assignments)
        return True

    def _reverts_in_order(self, operands: list[Expression]) -> bool:
        """The legacy code generator evaluates operands out of source order: two that can
        revert show the order through the revert data."""
        if not self._legacy:
            return False
        reverting = [e for e in operands if may_revert_or_have_effects(e, self._checked)]
        return len(reverting) > 1

    def _snapshot(self, expression: Expression, assignments: bool) -> None:
        value = get(expression)
        set_val(
            expression, self._copy(value, expression) if _may_change(value, assignments) else value
        )

    def _store_order_shows(self, targets: list[Any]) -> bool:
        """Whether a tuple assignment is stored right to left (Vyper copies its operands, so
        only aliasing targets show the order)"""
        if self._copies_operands:
            return _targets_may_alias(targets)
        return _stored_right_to_left(targets)

    def _snapshot_tuple_components(
        self, left: list[Any], right: list[Any], expression: AssignmentOperation
    ) -> list[Any]:
        """Copy right-hand components that an earlier component assignment could overwrite.

        `(a, b) = (b, a)` evaluates every right-hand component before assigning, so the
        assignment of `a` must not change the value later assigned to `b`.
        """
        values = list(right)
        for idx in range(1, len(values)):
            value = values[idx]
            # A storage reference is a pointer: solc copies through it when it assigns
            if _is_storage_reference(value) and not self._copies_operands:
                continue
            if _may_be_overwritten(value, left[:idx]):
                snapshot = TemporaryVariable(self._node)
                operation = Assignment(snapshot, value, value.type)
                operation.set_expression(expression)
                self._result.append(operation)
                values[idx] = snapshot
        return values

    def _component_pairs(
        self, left: list[Any], right: list[Any], expression: AssignmentOperation
    ) -> tuple[list[Any], list[Any]]:
        """The (target, value) leaves of a tuple assignment, in order. A nested tuple of targets
        takes the components of a nested tuple of values, or of a tuple-returning call."""
        if len(left) != len(right):
            raise SlithIRError(f"Tuple assignment of {len(right)} values to {len(left)} targets")
        targets: list[Any] = []
        values: list[Any] = []
        for target, value in zip(left, right, strict=True):
            if isinstance(target, list) and isinstance(value, TupleVariable):
                value = self._unpacked_components(value, len(target), expression)
            if isinstance(target, list):
                if not isinstance(value, list):
                    raise SlithIRError(f"Tuple of targets assigned {value} in {expression}")
                nested_targets, nested_values = self._component_pairs(target, value, expression)
                targets += nested_targets
                values += nested_values
            else:
                targets.append(target)
                values.append(value)
        return targets, values

    def _unpacked_components(
        self, value: TupleVariable, count: int, expression: AssignmentOperation
    ) -> list[TemporaryVariable]:
        components: list[TemporaryVariable] = []
        for index in range(count):
            component = TemporaryVariable(self._node)
            operation = Unpack(component, value, index)
            operation.set_expression(expression)
            self._result.append(operation)
            components.append(component)
        return components

    def _convert_unbox_assignment(
        self, left: list[Any], right: list[Any], expression: AssignmentOperation
    ) -> None:
        """`(a, (b, c)) = (x, (y, z))`: one assignment per component, nested ones included.

        solc stores the components right to left, which shows when targets alias: after
        `(y, y) = (1, 2)`, y is 1.
        """
        left, right = self._component_pairs(left, right, expression)
        if self._store_order_shows(left):
            left, right = left[::-1], right[::-1]
        right = self._snapshot_tuple_components(left, right, expression)
        return_type = expression.expression_return_type
        # Vyper's tuple assignments are untyped: each component has the type of its target
        untyped = return_type is None or return_type == ""
        typed_by_target = self._copies_operands and untyped
        if not expression.type or (untyped and not typed_by_target):
            return
        for target, value in zip(left, right, strict=True):
            if target is not None:
                # The type of the tuple, as `tuple()` for `(a, b) = (b, a)`, is not the type of
                # a component. A reference target is only typed later, as its value
                component_type = target.type if target.type is not None else value.type
                operation = convert_assignment(target, value, expression.type, component_type)
                operation.set_expression(expression)
                self._result.append(operation)

    def _post_assignement_operation(self, expression: AssignmentOperation) -> None:
        # An event or a creation function assigned to a local (see _assign_callable)
        if _assigned_callable(expression) is None:
            self._convert_assignment_operation(expression)

    def _convert_assignment_operation(self, expression: AssignmentOperation) -> None:
        left = get(expression.expression_left)
        right = get(expression.expression_right)
        operation: Operation
        if isinstance(left, list):  # tuple expression:
            if isinstance(right, list):  # unbox assignment
                self._convert_unbox_assignment(left, right, expression)
            else:
                assert isinstance(right, TupleVariable)
                self._unpack_into_targets(left, right, expression)
            set_val(expression, None)
        # Tuple with only one element. We need to convert the assignment to a Unpack
        # Ex:
        # (uint a,,) = g()
        elif (
            isinstance(left, LocalVariableInitFromTuple)
            and left.tuple_index is not None
            and isinstance(right, TupleVariable)
        ):
            operation = Unpack(left, right, left.tuple_index)
            operation.set_expression(expression)
            self._result.append(operation)
            set_val(expression, None)
        # For `InitArray`, the rhs is a list or singleton of `TupleExpression` elements.
        # Init of array e.g. uint8[2] var = [1,2];
        elif isinstance(right, list):
            operation = InitArray(right, left)
            operation.set_expression(expression)
            self._result.append(operation)
            set_val(expression, left)
        elif isinstance(left.type, StructureType) and isinstance(right, TupleVariable):
            self._structure_from_tuple(left, left.type.type, right, expression)
        else:
            operation = convert_assignment(
                left, right, expression.type, expression.expression_return_type
            )
            operation.set_expression(expression)
            self._result.append(operation)
            # Return left to handle
            # a = b = 1;
            set_val(expression, left)

    def _unpack_into_targets(
        self, left: list[Any], right: TupleVariable, expression: AssignmentOperation
    ) -> None:
        # Stored right to left (see _convert_unbox_assignment)
        indices = list(range(len(left)))
        if self._store_order_shows(left):
            indices.reverse()
        for index in indices:
            if left[index] is not None:
                operation = Unpack(left[index], right, index)
                operation.set_expression(expression)
                self._result.append(operation)

    def _structure_from_tuple(
        self,
        left: Any,
        structure: Structure,
        right: TupleVariable,
        expression: AssignmentOperation,
    ) -> None:
        """A `NewStructure` whose fields are unpacked from the tuple (see
        `slither.vyper_parsing.type_parsing.parse_type`)"""
        args = []
        for idx, elem in enumerate(structure.elems.values()):
            temp = TemporaryVariable(self._node)
            elem_type = elem.type
            assert elem_type is not None, f"{elem} is untyped"
            temp.type = elem_type
            args.append(temp)
            operation = Unpack(temp, right, idx)
            operation.set_expression(expression)
            self._result.append(operation)
        for arg in args:
            op = Argument(arg)
            op.set_expression(expression)
            self._result.append(op)
        call = TmpCall(structure, len(structure.elems), left, structure.name)
        call.set_expression(expression)
        self._result.append(call)

    def _post_binary_operation(self, expression: BinaryOperation) -> None:
        folded = self._folded(expression)
        if folded is not None:
            set_val(expression, folded)
            return
        left = get(expression.expression_left)
        right = get(expression.expression_right)
        val = TemporaryVariable(self._node)

        if expression.type in _signed_to_unsigned:
            new_left = TemporaryVariable(self._node)
            conv_left = TypeConversion(new_left, left, ElementaryType("int256"))
            new_left.set_type(ElementaryType("int256"))
            conv_left.set_expression(expression)
            self._result.append(conv_left)

            if expression.type != BinaryOperationType.RIGHT_SHIFT_ARITHMETIC:
                new_right = TemporaryVariable(self._node)
                conv_right = TypeConversion(new_right, right, ElementaryType("int256"))
                new_right.set_type(ElementaryType("int256"))
                conv_right.set_expression(expression)
                self._result.append(conv_right)
            else:
                new_right = right

            new_final = TemporaryVariable(self._node)
            operation = Binary(new_final, new_left, new_right, _signed_to_unsigned[expression.type])
            operation.common_type = expression.common_type
            operation.set_expression(expression)
            self._result.append(operation)

            conv_final = TypeConversion(val, new_final, ElementaryType("uint256"))
            val.set_type(ElementaryType("uint256"))
            conv_final.set_expression(expression)
            self._result.append(conv_final)
        else:
            operation = Binary(val, left, right, _binary_to_binary[expression.type])
            operation.common_type = expression.common_type
            _type_from_common_type(operation, expression)
            if self._in_yul and not BinaryType.return_bool(operation.type):
                # A Yul value is a word, whatever its operands denote: add(arr, 0x20) is an
                # address, not an array
                val.set_type(ElementaryType("uint256"))
            operation.set_expression(expression)
            self._result.append(operation)

        set_val(expression, val)

    def _post_call_expression(self, expression: CallExpression) -> None:
        assert isinstance(expression, CallExpression)
        folded = self._folded(expression)
        if folded is not None:
            set_val(expression, folded)
            return
        expression_called = expression.called
        if expression.binds_option:
            assert isinstance(expression_called, MemberAccess)
            set_val(expression, get(expression_called.expression))
            return

        called = get(expression_called)

        args = [get(a) for a in expression.arguments if a]
        val: TupleVariable | TemporaryVariable
        var: Operation
        for arg in args:
            arg_ = Argument(arg)
            arg_.set_expression(expression)
            self._result.append(arg_)
        if isinstance(called, Function):
            # internal call

            # If tuple

            if expression.type_call.startswith("tuple(") and expression.type_call != "tuple()":
                val = TupleVariable(self._node)
            else:
                val = TemporaryVariable(self._node)
            internal_call = InternalCall(
                called, len(args), val, expression.type_call, names=expression.names
            )
            called_identifier = unparenthesized(expression_called)
            if isinstance(called_identifier, Identifier):
                internal_call.dispatch = called_identifier.dispatch
            internal_call.set_expression(expression)
            self._result.append(internal_call)
            set_val(expression, val)

        # User defined types
        elif (
            isinstance(called, TypeAlias)
            and isinstance(expression_called, MemberAccess)
            and expression_called.member_name in ["wrap", "unwrap"]
            and len(args) == 1
        ):
            # wrap: underlying_type -> alias
            # unwrap: alias -> underlying_type
            dest_type: TypeAlias | ElementaryType = (
                called if expression_called.member_name == "wrap" else called.underlying_type
            )
            val = TemporaryVariable(self._node)
            var = TypeConversion(val, args[0], dest_type)
            var.set_expression(expression)
            val.set_type(dest_type)
            self._result.append(var)
            set_val(expression, val)

        # yul things
        elif called.name == "caller()":
            val = TemporaryVariable(self._node)
            var = Assignment(val, SolidityVariableComposed("msg.sender"), ElementaryType("uint256"))
            self._result.append(var)
            set_val(expression, val)
        elif called.name == "origin()":
            val = TemporaryVariable(self._node)
            var = Assignment(val, SolidityVariableComposed("tx.origin"), ElementaryType("uint256"))
            self._result.append(var)
            set_val(expression, val)
        elif called.name == "extcodesize(uint256)":
            val_ref = ReferenceVariable(self._node)
            var = Member(args[0], Constant("codesize"), val_ref)
            self._result.append(var)
            set_val(expression, val_ref)
        elif called.name == "selfbalance()":
            val = TemporaryVariable(self._node)
            var = TypeConversion(val, SolidityVariable("this"), ElementaryType("address"))
            val.set_type(ElementaryType("address"))
            self._result.append(var)

            val1 = ReferenceVariable(self._node)
            var1 = Member(val, Constant("balance"), val1)
            self._result.append(var1)
            set_val(expression, val1)
        elif called.name == "address()":
            val = TemporaryVariable(self._node)
            var = TypeConversion(val, SolidityVariable("this"), ElementaryType("address"))
            val.set_type(ElementaryType("address"))
            self._result.append(var)
            set_val(expression, val)
        elif called.name == "callvalue()":
            val = TemporaryVariable(self._node)
            var = Assignment(val, SolidityVariableComposed("msg.value"), ElementaryType("uint256"))
            self._result.append(var)
            set_val(expression, val)

        elif (
            called.name == "sstore(uint256,uint256)"
            and len(args) > 0
            and isinstance(args[0], StateVariable)
            and not args[0].is_constant
            and not args[0].is_transient
        ):
            # In assembly, a state variable denotes its slot (`x.slot`), and a constant its
            # value: `sstore(x.slot, v)` is the assignment `x := v` of the whole slot word (the
            # interpreter writes the word, whatever the type of x; analyses see the write of x).
            # `sload(x.slot)` stays a call reading the slot. For a transient x, sstore writes
            # the persistent slot with the number of x's transient slot: it stays a call.
            var = Assignment(args[0], args[1], ElementaryType("uint256"))
            self._result.append(var)
            set_val(expression, args[0])
        else:
            # If tuple
            if expression.type_call.startswith("tuple(") and expression.type_call != "tuple()":
                val = TupleVariable(self._node)
            else:
                val = TemporaryVariable(self._node)

            message_call = TmpCall(
                called, len(args), val, expression.type_call, names=expression.names
            )
            message_call.set_expression(expression)
            # Gas/value are only accessible here if the syntax {gas: , value: }
            # Is used over .gas().value()
            if expression.call_gas:
                call_gas = get(expression.call_gas)
                message_call.call_gas = call_gas
            if expression.call_value:
                call_value = get(expression.call_value)
                message_call.call_value = call_value
            if expression.call_salt:
                call_salt = get(expression.call_salt)
                message_call.call_salt = call_salt
            if expression.default_return_value is not None:
                message_call.call_default = get(expression.default_return_value)
            message_call.skip_contract_check = expression.skip_contract_check
            message_call.revert_on_failure = expression.revert_on_failure
            self._result.append(message_call)
            set_val(expression, val)

    def _post_conditional_expression(self, expression: ConditionalExpression) -> None:
        raise SlithIRError(f"Ternary operator are not convertible to SlithIR {expression}")

    def _post_elementary_type_name_expression(
        self,
        expression: ElementaryTypeNameExpression,
    ) -> None:
        set_val(expression, expression.type)

    def _post_identifier(self, expression: Identifier) -> None:
        value = expression.value
        called = _callable_local(value)
        if isinstance(called, Event):
            set_val(expression, called)
        elif isinstance(called, _Creation):
            # A local, see _callable_local
            assert isinstance(value, LocalVariable)
            val = TemporaryVariable(self._node)
            operation = TmpNewContract(called.contract_type, val)
            operation.set_expression(expression)
            if called.value_bound:
                operation.call_value = value
            self._result.append(operation)
            set_val(expression, val)
        else:
            if expression.dispatch is not None and isinstance(value, Function):
                self._node.add_dispatch_site(value, expression.dispatch)
            set_val(expression, value)

    def _post_index_access(self, expression: IndexAccess) -> None:
        left = get(expression.expression_left)
        right = get(expression.expression_right)
        operation: Operation
        # Left can be a type for abi.decode(var, uint[2])
        if isinstance(left, (Type, Contract, Enum, Structure)):
            # Nested type are not yet supported by abi.decode, so the assumption
            # Is that the right variable must be a constant
            assert isinstance(right, Constant)
            # Case for abi.decode(var, I[2]) where I is an interface/contract or an enum
            if isinstance(left, (Contract, Enum, Structure)):
                left = UserDefinedType(left)
            t = ArrayType(left, int(right.value))
            set_val(expression, t)
            return
        if isinstance(left, TupleVariable) and isinstance(right, Constant):
            # Vyper indexes the tuple a call returns: `self.f()[0]`
            component = TemporaryVariable(self._node)
            unpack = Unpack(component, left, int(str(right.value)))
            unpack.set_expression(expression)
            self._result.append(unpack)
            set_val(expression, component)
            return
        val = ReferenceVariable(self._node)

        if isinstance(left, LocalVariable) and isinstance(left.type, StructureType):
            # We rewrite the index access to a tuple variable as
            # an access to its field i.e. the 0th element is the field "_0"
            # (see `slither.vyper_parsing.type_parsing.parse_type`)
            operation = Member(left, Constant("_" + str(right)), val)
            operation.set_expression(expression)
            self._result.append(operation)
            set_val(expression, val)
            return

        # access to anonymous array
        # such as [0,1][x]
        if isinstance(left, list):
            init_array_val = TemporaryVariable(self._node)
            init_array_right = left
            left = init_array_val
            operation = InitArray(init_array_right, init_array_val)
            operation.set_expression(expression)
            self._result.append(operation)

        operation = Index(val, left, right)
        operation.set_expression(expression)
        self._result.append(operation)
        set_val(expression, val)

    def _post_index_range_access(self, expression: IndexRangeAccess) -> None:
        base = get(expression.base)
        assert is_valid_rvalue(base)
        bounds: list[RVALUE | None] = []
        for bound in (expression.start, expression.end):
            value = None if bound is None else get(bound)
            assert value is None or is_valid_rvalue(value)
            bounds.append(value)
        val = TemporaryVariable(self._node)
        base_type = base.type if isinstance(base, (Variable, SolidityVariable)) else None
        if isinstance(base_type, Type):
            val.set_type(base_type)
        operation = IndexRange(val, base, bounds[0], bounds[1])
        operation.set_expression(expression)
        self._result.append(operation)
        set_val(expression, val)

    def _post_literal(self, expression: Literal) -> None:
        expression_type = expression.type
        assert isinstance(expression_type, ElementaryType)
        value = expression.value
        # Constant only supports str values (asserted in its constructor)
        assert isinstance(value, str)
        original = f'hex"{value[2:]}"' if expression.hex_written else None
        cst = Constant(value, expression_type, expression.subdenomination, original)
        set_val(expression, cst)

    def _post_member_access(self, expression: MemberAccess) -> None:
        expr = get(expression.expression)

        # Look for type(X).max / min
        # Because we looked at the AST structure, we need to look into the nested expression
        # Hopefully this is always on a direct sub field, and there is no weird construction

        accessed = unparenthesized(expression.expression)
        if isinstance(accessed, CallExpression) and expression.member_name in ["min", "max"]:
            if isinstance(accessed.called, Identifier):
                if accessed.called.value == SolidityFunction("type()"):
                    assert len(accessed.arguments) == 1
                    val = TemporaryVariable(self._node)
                    type_expression_found = accessed.arguments[0]
                    type_found: ElementaryType | UserDefinedType
                    if isinstance(type_expression_found, ElementaryTypeNameExpression):
                        type_expression_found_type = type_expression_found.type
                        assert isinstance(type_expression_found_type, ElementaryType)
                        type_found = type_expression_found_type
                        min_value = type_found.min
                        max_value = type_found.max
                        constant_type = type_found
                    else:
                        # type(enum).max/min
                        # Case when enum is in another contract e.g. type(C.E).max
                        type_found_in_expression = enum_of_type_argument(type_expression_found)
                        if type_found_in_expression is None:
                            raise SlithIRError(
                                f"Enum not found for {type_expression_found} in {expression}"
                            )
                        type_found = UserDefinedType(type_found_in_expression)
                        constant_type = None
                        min_value = type_found_in_expression.min
                        max_value = type_found_in_expression.max
                    if expression.member_name == "min":
                        op = Assignment(
                            val,
                            Constant(str(min_value), constant_type),
                            type_found,
                        )
                    else:
                        op = Assignment(
                            val,
                            Constant(str(max_value), constant_type),
                            type_found,
                        )
                    self._result.append(op)
                    set_val(expression, val)
                    return

        # This does not support solidity 0.4 contract_name.balance
        if (
            isinstance(expr, Variable)
            and expr.type == ElementaryType("address")
            and expression.member_name in ["balance", "code", "codehash"]
        ):
            val = TemporaryVariable(self._node)
            name = expression.member_name + "(address)"
            sol_func = SolidityFunction(name)
            s = SolidityCall(
                sol_func,
                1,
                val,
                sol_func.return_type,
            )
            s.set_expression(expression)
            s.arguments.append(expr)
            self._result.append(s)
            set_val(expression, val)
            return

        if isinstance(expr, TypeAlias) and expression.member_name in ["wrap", "unwrap"]:
            # The logic is be handled by _post_call_expression
            set_val(expression, expr)
            return

        if isinstance(expr, Contract) and isinstance(expression.declaration, _TYPE_MEMBERS):
            # A type or an error declared in a contract, as in `abi.decode(d, (L.S))`, `C.E.A`
            # or `C.Err.selector`: the declaration itself
            set_val(expression, expression.declaration)
            return
        if isinstance(expr, Contract):
            # C.x, with x a state variable of the contract or of a base: the variable itself
            variable = self._own_state_variable(expr, expression.member_name)
            if variable is not None:
                set_val(expression, variable)
                return

        val_ref = ReferenceVariable(self._node)
        member = Member(expr, Constant(expression.member_name), val_ref)
        member.set_expression(expression)
        self._result.append(member)
        set_val(expression, val_ref)

    def _own_state_variable(self, contract: Contract, name: str) -> StateVariable | None:
        """The state variable `name` of contract, if the node's contract has it"""
        function = self._node.function
        if not isinstance(function, FunctionContract):
            return None
        variable = contract.get_state_variable_from_name(name)
        if variable is None or variable not in function.contract.state_variables:
            return None
        return variable

    def _post_new_array(self, expression: NewArray) -> None:
        val = TemporaryVariable(self._node)
        operation = TmpNewArray(expression.array_type, val)
        operation.set_expression(expression)
        self._result.append(operation)
        set_val(expression, val)

    def _post_new_contract(self, expression: NewContract) -> None:
        val = TemporaryVariable(self._node)
        operation = TmpNewContract(expression.contract_type, val)
        operation.set_expression(expression)
        if expression.call_value:
            call_value = get(expression.call_value)
            operation.call_value = call_value
        if expression.call_salt:
            call_salt = get(expression.call_salt)
            operation.call_salt = call_salt

        self._result.append(operation)
        set_val(expression, val)

    def _post_new_elementary_type(self, expression: NewElementaryType) -> None:
        # TODO unclear if this is ever used?
        val = TemporaryVariable(self._node)
        operation = TmpNewElementaryType(expression.type, val)
        operation.set_expression(expression)
        self._result.append(operation)
        set_val(expression, val)

    def _post_tuple_expression(self, expression: TupleExpression) -> None:
        if expression.array_type is not None:
            # An array literal is a value of its own type, created element by element
            elements = [get(e) for e in expression.expressions if e is not None]
            if len(elements) != len(expression.expressions):
                raise SlithIRError(f"Array literal with an omitted element: {expression}")
            array = TemporaryVariable(self._node)
            array.set_type(expression.array_type)
            operation = InitArray(elements, array)
            operation.set_expression(expression)
            self._result.append(operation)
            set_val(expression, array)
            return
        all_expressions = [get(e) if e else None for e in expression.expressions]
        if len(all_expressions) == 1:
            val = all_expressions[0]
        else:
            val = all_expressions
        set_val(expression, val)

    def _post_type_conversion(self, expression: expressions.TypeConversion) -> None:
        assert expression.expression
        expr = get(expression.expression)
        val = TemporaryVariable(self._node)
        expression_type = expression.type
        assert isinstance(expression_type, (TypeAlias, UserDefinedType, ElementaryType, ArrayType))
        operation = TypeConversion(val, expr, expression_type)
        val.set_type(expression.type)
        operation.set_expression(expression)
        self._result.append(operation)
        set_val(expression, val)

    def _post_unary_operation(self, expression: UnaryOperation) -> None:
        folded = self._folded(expression)
        if folded is not None:
            set_val(expression, folded)
            return
        value = get(expression.expression)
        operation: Operation
        if expression.type in [UnaryOperationType.BANG, UnaryOperationType.TILD]:
            lvalue = TemporaryVariable(self._node)
            if self._in_yul and expression.type is UnaryOperationType.TILD:
                lvalue.set_type(ElementaryType("uint256"))
            operation = Unary(lvalue, value, _unary_to_unary[expression.type])
            operation.set_expression(expression)
            self._result.append(operation)
            set_val(expression, lvalue)
        elif expression.type in [UnaryOperationType.DELETE]:
            operation = Delete(value, value)
            operation.set_expression(expression)
            self._result.append(operation)
            set_val(expression, value)
        elif expression.type in [UnaryOperationType.PLUSPLUS_PRE]:
            operation = Binary(value, value, Constant("1", value.type), BinaryType.ADDITION)
            operation.set_expression(expression)
            operation.set_origin(Origin.INCDEC_PRE)
            self._result.append(operation)
            set_val(expression, value)
        elif expression.type in [UnaryOperationType.MINUSMINUS_PRE]:
            operation = Binary(value, value, Constant("1", value.type), BinaryType.SUBTRACTION)
            operation.set_expression(expression)
            operation.set_origin(Origin.INCDEC_PRE)
            self._result.append(operation)
            set_val(expression, value)
        elif expression.type in [UnaryOperationType.PLUSPLUS_POST]:
            lvalue = TemporaryVariable(self._node)
            operation = Assignment(lvalue, value, value.type)
            operation.set_expression(expression)
            operation.set_origin(Origin.INCDEC_POST)
            self._result.append(operation)
            operation = Binary(value, value, Constant("1", value.type), BinaryType.ADDITION)
            operation.set_expression(expression)
            operation.set_origin(Origin.INCDEC_POST)
            self._result.append(operation)
            set_val(expression, lvalue)
        elif expression.type in [UnaryOperationType.MINUSMINUS_POST]:
            lvalue = TemporaryVariable(self._node)
            operation = Assignment(lvalue, value, value.type)
            operation.set_expression(expression)
            operation.set_origin(Origin.INCDEC_POST)
            self._result.append(operation)
            operation = Binary(value, value, Constant("1", value.type), BinaryType.SUBTRACTION)
            operation.set_expression(expression)
            operation.set_origin(Origin.INCDEC_POST)
            self._result.append(operation)
            set_val(expression, lvalue)
        elif expression.type in [UnaryOperationType.PLUS_PRE]:
            set_val(expression, value)
        # Only MINUS_PRE is left: the branches above handle every other unary operation
        else:
            lvalue = TemporaryVariable(self._node)
            operation = Binary(lvalue, Constant("0", value.type), value, BinaryType.SUBTRACTION)
            operation.set_expression(expression)
            operation.set_origin(Origin.UNARY_MINUS)
            self._result.append(operation)
            set_val(expression, lvalue)
