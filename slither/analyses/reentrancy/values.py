"""Symbolic values of the reentrancy analysis and the evaluation of SlithIR values.

Values are constants, symbols that are fixed during a call frame (msg.sender,
parameters at entry, this), TOP (unknown), or values derived from storage. Storage
locations are access paths (slither.analyses.access_path); a value used as a mapping
key or array index becomes the path's key (`key_of`).
"""

from collections.abc import Callable
from dataclasses import dataclass

from slither.analyses.access_path import (
    CALLER,
    OTHER_CALLER,
    TOP,
    Hashed,
    AccessPath,
    Const,
    Key,
    Opaque,
    Sym,
    Top,
    keys_may_alias,
)
from slither.core.declarations.solidity_variables import (
    SolidityVariable,
    SolidityVariableComposed,
)
from slither.core.expressions.literal import Literal
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations.binary import BinaryType
from slither.slithir.operations.operation import Operation
from slither.slithir.variables.constant import Constant
from slither.utils.integer_conversion import convert_string_to_int

# The operations leading to an external call: internal calls first, the external call last
CallSiteId = tuple[Operation, ...]


@dataclass(frozen=True)
class CallSuccess:
    """The success flag returned by a low-level call or send, or its negation."""

    call: Operation
    positive: bool = True

    def negated(self) -> "CallSuccess":
        return CallSuccess(self.call, not self.positive)

    def __str__(self) -> str:
        return ("" if self.positive else "!") + "success"


@dataclass(frozen=True)
class Stored:
    """A value read from storage, with the external calls already made when it was read."""

    path: AccessPath
    epoch: frozenset[CallSiteId]

    def __str__(self) -> str:
        return f"load({self.path})"


@dataclass(frozen=True)
class Unchanged:
    """The result of comparing a slot with a copy of it read before some calls."""

    path: AccessPath
    calls: frozenset[CallSiteId]

    def __str__(self) -> str:
        return f"unchanged({self.path})"


@dataclass(frozen=True)
class Derived:
    """A value computed from storage reads."""

    paths: frozenset[AccessPath]

    def __str__(self) -> str:
        return "f(" + ", ".join(sorted(str(p) for p in self.paths)) + ")"


SymValue = Const | Sym | Top | Hashed | CallSuccess | Stored | Unchanged | Derived

# The length of a storage array read from storage: an index equal to it is FRESH
STORED_LENGTH = Sym("<length>")
THIS = Sym("this")


def storage_dependencies(value: SymValue) -> frozenset[AccessPath]:
    """The storage slots a value was computed from."""
    if isinstance(value, Stored):
        return frozenset({value.path})
    if isinstance(value, Derived):
        return value.paths
    return frozenset()


def key_of(value: SymValue) -> Key:
    """The key of an index or slot computed as value."""
    if isinstance(value, (Const, Sym, Top, Hashed)):
        return value
    return Opaque(value)


_INTEGER_FOLDS: dict[BinaryType, Callable[[int, int], int | bool]] = {
    BinaryType.LESS: lambda a, b: a < b,
    BinaryType.GREATER: lambda a, b: a > b,
    BinaryType.LESS_EQUAL: lambda a, b: a <= b,
    BinaryType.GREATER_EQUAL: lambda a, b: a >= b,
    BinaryType.ADDITION: lambda a, b: a + b,
    BinaryType.SUBTRACTION: lambda a, b: a - b,
    BinaryType.MULTIPLICATION: lambda a, b: a * b,
    BinaryType.AND: lambda a, b: a & b,
    BinaryType.OR: lambda a, b: a | b,
    BinaryType.CARET: lambda a, b: a ^ b,
}


def constant_value(constant: Constant) -> SymValue:
    value = constant.value
    if isinstance(value, (bool, int, str)):
        return Const(value)
    return TOP


def solidity_variable_value(variable: SolidityVariable, principal: Sym) -> SymValue:
    if isinstance(variable, SolidityVariableComposed):
        if variable.name == "msg.sender":
            return principal
        if variable.name == "tx.origin":
            return Sym("tx.origin")
        return TOP
    if variable.name == "this":
        return THIS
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
    flag = _compared_flag(left, right)
    if flag is not None:
        return flag
    if isinstance(left, Const) and isinstance(right, Const):
        return Const(left.value == right.value)
    if isinstance(left, Sym) and isinstance(right, Sym):
        return _equal_symbols(left, right)
    return TOP


def _compared_flag(left: SymValue, right: SymValue) -> CallSuccess | None:
    """success == true is success, success == false its negation."""
    for flag, other in ((left, right), (right, left)):
        if isinstance(flag, CallSuccess) and isinstance(other, Const):
            if isinstance(other.value, bool):
                return flag if other.value else flag.negated()
    return None


def _equal_symbols(left: Sym, right: Sym) -> SymValue:
    if left.name == right.name:
        return Const(True)
    return TOP if keys_may_alias(left, right) else Const(False)


def _is_privileged_check(left: SymValue, right: SymValue) -> bool:
    """msg.sender == x, with x an address read from storage (an owner, an admin)."""
    for caller, other in ((left, right), (right, left)):
        if caller in (CALLER, OTHER_CALLER) and isinstance(other, Stored):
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
    fold = _INTEGER_FOLDS.get(op)
    if fold is None or not isinstance(left, Const) or not isinstance(right, Const):
        return TOP
    a, b = left.value, right.value
    if not isinstance(a, int) or not isinstance(b, int):
        return TOP
    return Const(fold(a, b))


def negate(value: SymValue) -> SymValue:
    if isinstance(value, CallSuccess):
        return value.negated()
    if isinstance(value, (Stored, Derived)):
        return Derived(storage_dependencies(value))
    if isinstance(value, Const) and isinstance(value.value, bool):
        return Const(not value.value)
    return TOP
