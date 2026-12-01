"""Symbolic values of the reentrancy analysis and the evaluation of SlithIR values.

Values are constants, symbols that are fixed during a call frame (msg.sender,
parameters at entry, this), TOP (unknown), or values derived from storage. Storage
locations are access paths (slither.analyses.access_path); a value used as a mapping
key or array index becomes the path's key (`key_of`).
"""

from collections.abc import Callable, Hashable
from dataclasses import dataclass

from slither.analyses.access_path import (
    CALLER,
    OTHER_CALLER,
    TOP,
    Hashed,
    AccessPath,
    Const,
    Element,
    GhostRoot,
    Key,
    Opaque,
    Sym,
    Top,
    keys_may_alias,
)
from slither.analyses.storage_pointer.propagation import folded_constant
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
# In the epoch of a load: the load is the caller's, passed as an argument (no call is empty)
PASSED: CallSiteId = ()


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
    """A value computed from storage reads: the loads it may depend on, each with its
    epoch (the calls made before it), so that a value computed after a call still tells
    which of its loads happened before the call."""

    sources: frozenset[Stored]
    # The slots in a divisor or a subtrahend: raising them lowers the value
    inverse: frozenset[AccessPath] = frozenset()

    @property
    def paths(self) -> frozenset[AccessPath]:
        return frozenset(s.path for s in self.sources)

    def __str__(self) -> str:
        return "f(" + ", ".join(sorted(str(p) for p in self.paths)) + ")"


@dataclass(frozen=True)
class DerivedKey:
    """The key of a slot computed from storage reads: the roots of the slots read. A key
    names no load and no epoch, so the keys of a loop's iterates are drawn from the finite
    set of roots, and keys nesting loads of keyed slots cannot grow without bound."""

    roots: frozenset[Hashable]

    def __str__(self) -> str:
        return "f(" + ", ".join(sorted(str(r) for r in self.roots)) + ")"


@dataclass(frozen=True)
class TokenMove:
    """Call data moving tokens (`abi.encodeCall(IERC20.transferFrom, (..))`): the holders
    whose balances a call sending it to a token writes, this contract standing for the
    caller."""

    holders: tuple["SymValue", ...]

    def __str__(self) -> str:
        return "move(" + ", ".join(str(h) for h in self.holders) + ")"


SymValue = Const | Sym | Top | Hashed | CallSuccess | Stored | Unchanged | Derived | TokenMove

# The length of a storage array read from storage: an index equal to it is FRESH
STORED_LENGTH = Sym("<length>")
THIS = Sym("this")
_FIXED = "fixed:"
# The ether balance of the analyzed contract, as a slot: payable entry points and calls
# sending ether change it (before the callee can reenter), address(this).balance loads it
BALANCE = AccessPath(GhostRoot("<balance>"))
# The balances of tokens whose code is unknown, keyed by token then holder: balanceOf loads
# them, and the calls moving tokens (transfer, transferFrom, mint, burn) write them
TOKEN_BALANCES = GhostRoot("<token balances>")


def token_balance(token: SymValue, holder: SymValue) -> AccessPath:
    return AccessPath(TOKEN_BALANCES, (Element(key_of(token)), Element(key_of(holder))))


def loads(value: SymValue | None) -> frozenset[Stored]:
    """The storage loads a value was computed from, with their epochs."""
    if isinstance(value, Stored):
        return frozenset({value})
    if isinstance(value, Derived):
        return value.sources
    return frozenset()


def storage_dependencies(value: SymValue) -> frozenset[AccessPath]:
    """The storage slots a value was computed from."""
    if isinstance(value, Stored):
        return frozenset({value.path})
    if isinstance(value, Derived):
        return value.paths
    return frozenset()


def passed(value: SymValue) -> SymValue:
    """value as a callee's argument: its loads are marked as the caller's (PASSED)."""
    if isinstance(value, Stored):
        return Stored(value.path, value.epoch | {PASSED})
    if isinstance(value, Derived):
        marked = frozenset(Stored(s.path, s.epoch | {PASSED}) for s in value.sources)
        return Derived(marked, value.inverse)
    return value


def derived(sources: frozenset[Stored], inverse: frozenset[AccessPath] = frozenset()) -> SymValue:
    """An unknown value computed from sources: TOP if it depends on no load."""
    return Derived(sources, inverse) if sources else TOP


def inverse_dependencies(value: SymValue | None) -> frozenset[AccessPath]:
    """The slots raising which lowers the value (see Derived.inverse)."""
    return value.inverse if isinstance(value, Derived) else frozenset()


def join_values(left: SymValue, right: SymValue) -> SymValue:
    """The least upper bound of two values: equal values, or an unknown value depending on
    the loads of both. Values form a flat lattice under a chain of load sets (Derived),
    whose height is bounded by the loads of the function (see DerivedKey)."""
    if left == right:
        return left
    return derived(
        loads(left) | loads(right), inverse_dependencies(left) | inverse_dependencies(right)
    )


def key_of(value: SymValue) -> Key:
    """The key of an index or slot computed as value."""
    if isinstance(value, (Const, Sym, Top, Hashed)):
        return value
    if isinstance(value, Derived):
        return Opaque(DerivedKey(frozenset(s.path.root for s in value.sources)))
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
    """Value of a constant state variable: a literal, or an expression that folds to an
    integer, as the storage-pointer analysis folds it (a keccak256 namespace, bytes32 read
    as a number)."""
    expression = variable.expression
    if isinstance(expression, Literal) and isinstance(expression.type, ElementaryType):
        if expression.type.name == "bool":
            return Const(expression.value == "true")
    folded = folded_constant(variable)
    if folded is not None:
        return Const(folded)
    if not isinstance(expression, Literal):
        return TOP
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
    if attacker and (_is_privileged_check(left, right) or _is_self_check(left, right)):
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


def _is_self_check(left: SymValue, right: SymValue) -> bool:
    """msg.sender == this: an attacker calling from its own contract is not this one."""
    return {left, right} in ({CALLER, THIS}, {OTHER_CALLER, THIS})


def fixed_address(variable_name: str) -> Sym:
    """The value of an immutable: fixed at deployment, unknown to the analysis."""
    return Sym(f"{_FIXED}{variable_name}")


def _is_fixed(value: SymValue) -> bool:
    """An immutable, or a literal or constant address (not zero)."""
    if isinstance(value, Sym):
        return value.name.startswith(_FIXED)
    return isinstance(value, Const) and type(value.value) is int and value.value != 0


def _is_privileged_check(left: SymValue, right: SymValue) -> bool:
    """msg.sender == x, with x an address read from storage (an owner, an admin), an
    immutable or a constant address."""
    for caller, other in ((left, right), (right, left)):
        if caller in (CALLER, OTHER_CALLER) and (isinstance(other, Stored) or _is_fixed(other)):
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
    inverse = inverse_dependencies(left) | inverse_dependencies(right)
    if op in (BinaryType.DIVISION, BinaryType.SUBTRACTION):
        inverse |= storage_dependencies(right)
    return derived(loads(left) | loads(right), inverse)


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
        return Derived(loads(value))
    if isinstance(value, Const) and isinstance(value.value, bool):
        return Const(not value.value)
    return TOP
