"""Symbolic evaluation of SlithIR values for the reentrancy analysis."""

from slither.analyses.reentrancy.storage import (
    OTHER_SENDER,
    SENDER,
    TOP,
    CallSuccess,
    Const,
    Derived,
    Stored,
    Sym,
    SymValue,
    Top,
    Unchanged,
    storage_dependencies,
)
from slither.core.declarations.solidity_variables import (
    SolidityVariable,
    SolidityVariableComposed,
)
from slither.core.expressions.literal import Literal
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations.binary import BinaryType
from slither.slithir.variables.constant import Constant
from slither.utils.integer_conversion import convert_string_to_int

_ORDER = {
    BinaryType.LESS: lambda a, b: a < b,
    BinaryType.GREATER: lambda a, b: a > b,
    BinaryType.LESS_EQUAL: lambda a, b: a <= b,
    BinaryType.GREATER_EQUAL: lambda a, b: a >= b,
}

_ARITHMETIC = {
    BinaryType.ADDITION: lambda a, b: a + b,
    BinaryType.SUBTRACTION: lambda a, b: a - b,
    BinaryType.MULTIPLICATION: lambda a, b: a * b,
    BinaryType.AND: lambda a, b: a & b,
    BinaryType.OR: lambda a, b: a | b,
    BinaryType.CARET: lambda a, b: a ^ b,
}

_DISTINCT = frozenset({SENDER, OTHER_SENDER})


def constant_value(constant: Constant) -> SymValue:
    value = constant.value
    if isinstance(value, (bool, int, str)):
        return Const(value)
    return TOP


def solidity_variable_value(variable: SolidityVariable, principal: str) -> SymValue:
    if isinstance(variable, SolidityVariableComposed):
        if variable.name == "msg.sender":
            return Sym(principal)
        if variable.name == "tx.origin":
            return Sym("tx.origin")
        return TOP
    if variable.name == "this":
        return Sym("this")
    return TOP


def literal_value(variable: StateVariable) -> SymValue:
    """Value of a constant state variable initialized with a literal."""
    expression = variable.expression
    if not isinstance(expression, Literal):
        return TOP
    if isinstance(expression.type, ElementaryType) and expression.type.name == "bool":
        return Const(expression.value == "true")
    value = expression.converted_value
    if isinstance(value, bytes):
        return TOP
    try:
        return Const(convert_string_to_int(value))
    except ValueError:
        return TOP


def _equal(left: SymValue, right: SymValue, attacker: bool) -> SymValue:
    if isinstance(left, Stored) and isinstance(right, Stored) and left.path == right.path:
        return Unchanged(left.path, frozenset(right.epoch ^ left.epoch))
    if attacker and _is_privileged_check(left, right):
        return Const(False)
    for flag, other in ((left, right), (right, left)):
        if isinstance(flag, CallSuccess) and isinstance(other, Const):
            if other.value is True:
                return flag
            if other.value is False:
                return flag.negated()
    if isinstance(left, Const) and isinstance(right, Const):
        return Const(left.value == right.value)
    if isinstance(left, Sym) and isinstance(right, Sym):
        if left.name == right.name:
            return Const(True)
        if frozenset({left.name, right.name}) == _DISTINCT:
            return Const(False)
    return TOP


def _is_privileged_check(left: SymValue, right: SymValue) -> bool:
    """msg.sender == x, with x an address read from storage (an owner, an admin)."""
    for caller, other in ((left, right), (right, left)):
        if isinstance(caller, Sym) and caller.name in _DISTINCT and isinstance(other, Stored):
            return True
    return False


def _logical(op: BinaryType, left: SymValue, right: SymValue) -> SymValue:
    absorbing = op is BinaryType.OROR
    for value in (left, right):
        if isinstance(value, Const) and value.value is absorbing:
            return Const(absorbing)
    if isinstance(left, Const) and isinstance(right, Const):
        return Const(not absorbing)
    return TOP


def fold_binary(op: BinaryType, left: SymValue, right: SymValue, attacker: bool) -> SymValue:
    """Fold a binary operation. In an attacker's frame, the caller is assumed not to be a
    privileged account stored in the contract (msg.sender == owner is false)."""
    value = _fold_binary(op, left, right, attacker)
    if not isinstance(value, Top):
        return value
    dependencies = storage_dependencies(left) | storage_dependencies(right)
    return Derived(dependencies) if dependencies else TOP


def _fold_binary(op: BinaryType, left: SymValue, right: SymValue, attacker: bool) -> SymValue:
    if op in (BinaryType.ANDAND, BinaryType.OROR):
        return _logical(op, left, right)
    if op is BinaryType.EQUAL:
        return _equal(left, right, attacker)
    if op is BinaryType.NOT_EQUAL:
        return negate(_equal(left, right, attacker))
    if not isinstance(left, Const) or not isinstance(right, Const):
        return TOP
    a, b = left.value, right.value
    if not isinstance(a, int) or not isinstance(b, int):
        return TOP
    if op in _ORDER:
        return Const(_ORDER[op](a, b))
    if op in _ARITHMETIC:
        return Const(_ARITHMETIC[op](a, b))
    return TOP


def negate(value: SymValue) -> SymValue:
    if isinstance(value, CallSuccess):
        return value.negated()
    if isinstance(value, (Stored, Derived)):
        return Derived(storage_dependencies(value))
    if isinstance(value, Const) and isinstance(value.value, bool):
        return Const(not value.value)
    return TOP
