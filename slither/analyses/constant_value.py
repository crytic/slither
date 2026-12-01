"""Constant values of initializers and operations, folded at compile time.

Backed by constant folding over the source expressions: callers get plain values, not
expressions.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from slither.core.expressions import (
    BinaryOperation,
    CallExpression,
    Identifier,
    Literal,
    TupleExpression,
    TypeConversion,
    UnaryOperation,
)
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.expressions.expression import Expression
from slither.core.solidity_types import ArrayType
from slither.core.solidity_types.bounded_array_type import BoundedArrayType
from slither.core.solidity_types.type import Type
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.top_level_variable import TopLevelVariable
from slither.core.variables.variable import Variable
from slither.slithir.variables.state_variable import StateIRVariable
from slither.visitors.expression.constants_folding import ConstantFolding, NotConstant
from slither.visitors.expression.export_values import ExportValues

if TYPE_CHECKING:
    from slither.slithir.operations import Operation


@dataclass(frozen=True, slots=True)
class FoldedConstant:
    """A folded value: value as written, converted_value with any subdenomination applied (1
    ether is 10**18), text as Slither prints the literal"""

    _literal: Literal

    @property
    def value(self) -> int | str | bytes:
        return self._literal.value

    @property
    def converted_value(self) -> int | str | bytes:
        return self._literal.converted_value

    @property
    def text(self) -> str:
        return str(self._literal)

    @property
    def type(self) -> Type | str:
        return self._literal.type


def _constant(literal: Literal) -> FoldedConstant:
    return FoldedConstant(literal)


def _fold(expression: Expression | None, to_type: str | Type) -> FoldedConstant | None:
    if expression is None:
        return None
    try:
        return _constant(ConstantFolding(expression, to_type).result())
    except NotConstant:
        return None


def fold_initializer(variable: Variable, to_type: str | Type) -> FoldedConstant | None:
    """The initial value of variable converted to to_type, if it folds to a constant"""
    return _fold(variable.expression, to_type)


def fold_operation(ir: "Operation", to_type: str | Type) -> FoldedConstant | None:
    """The value of the construct ir was lowered from, if it folds to a constant"""
    return _fold(ir.expression, to_type)


def literal_initializer(variable: Variable) -> FoldedConstant | None:
    """The initial value of variable when it is a literal (`uint x = 1 ether;`, not `1 + 1`)"""
    expression = variable.expression
    return _constant(expression) if isinstance(expression, Literal) else None


def folded_constant(variable: Variable) -> int | None:
    """The integer value of a constant state or file-level variable, if it folds: integers as
    uint256, and bytes up to 32 long (bytes32(uint256(2)), keccak256 namespaces) as big-endian
    integers"""
    if not variable.is_constant or variable.expression is None:
        return None
    try:
        folded = fold_initializer(variable, "uint256")
        if folded is None:
            return None
        value = folded.converted_value
    except (ValueError, TypeError, AttributeError):
        return None
    if isinstance(value, bytes) and len(value) <= 32:
        return int.from_bytes(value, "big")
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def constant_variable(value: object) -> StateVariable | TopLevelVariable | None:
    """The `constant` state or file-level variable value is, if it is one; the SSA versions of a
    state variable are that variable"""
    if isinstance(value, StateIRVariable):
        value = value.non_ssa_version
    if isinstance(value, (StateVariable, TopLevelVariable)) and value.is_constant:
        return value
    return None


def folded_variable(value: object) -> int | None:
    """folded_constant of the constant state or file-level variable value is; None for any
    other value"""
    variable = constant_variable(value)
    return None if variable is None else folded_constant(variable)


def converted_literal_initializer(variable: Variable) -> FoldedConstant | None:
    """The literal of an initializer converting one, `IFoo(0x42...)` (conversions of other
    expressions, even constant ones, give None)"""
    expression = variable.expression
    if isinstance(expression, TypeConversion) and isinstance(expression.expression, Literal):
        return _constant(expression.expression)
    return None


def length_state_variables(array_type: Type) -> list[StateVariable]:
    """The state variables (constants) the length of a fixed array type is written with, as in
    `uint[N] a`, and the bound of Vyper's `DynArray[T, N]`"""
    length: Expression | None = None
    if isinstance(array_type, BoundedArrayType):
        length = array_type.max_length_expression
    elif isinstance(array_type, ArrayType):
        length = array_type.length
    if not length:
        return []
    return [v for v in ExportValues(length).result() if isinstance(v, StateVariable)]


_FOLDED_SHAPES = (
    BinaryOperation,
    UnaryOperation,
    Identifier,
    TupleExpression,
    TypeConversion,
    CallExpression,
)


def initializer_constant(variable: Variable, to_type: str | Type) -> FoldedConstant | None:
    """The initial value of variable: a literal as written, an operation, conversion, call or
    name folded to to_type; None when it does not fold. The folding errors other than not
    being constant (ValueError, TypeError, AttributeError) propagate."""
    expression = variable.expression
    if isinstance(expression, _FOLDED_SHAPES):
        try:
            expression = ConstantFolding(expression, to_type).result()
        except NotConstant:
            return None
    return _constant(expression) if isinstance(expression, Literal) else None


def has_initializer(variable: Variable) -> bool:
    """Whether variable is declared with an initial value"""
    return variable.expression is not None


def initializer_text(variable: Variable) -> str:
    """The initial value of variable as Slither prints it ("None" without one)"""
    return str(variable.expression)


def constant_state_variable(name: str, value: str, value_type: ElementaryType) -> StateVariable:
    """A constant state variable initialized with the literal value, standing for a storage slot
    written as a literal in assembly"""
    variable = StateVariable()
    variable.name = name
    variable.expression = Literal(value, value_type)
    variable.is_constant = True
    variable.type = value_type
    return variable
