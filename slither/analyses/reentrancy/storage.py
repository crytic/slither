"""Symbolic values and storage paths used by the reentrancy analysis.

A storage path names a storage location precisely enough to decide whether two
accesses may touch the same slot: balances[msg.sender] and balances[to] may
alias, balances[1] and balances[2] never do, and neither do s.a and s.b. Keys
are symbolic values: constants, symbols that are fixed during a call frame
(msg.sender, parameters at entry, this) or TOP (unknown).
"""

from dataclasses import dataclass
from enum import Enum

ConstValue = int | bool | str


@dataclass(frozen=True)
class Const:
    value: ConstValue

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True)
class Sym:
    """A value that is fixed for the whole call frame, such as msg.sender."""

    name: str

    def __str__(self) -> str:
        return self.name


class Top(Enum):
    TOP = "TOP"

    def __str__(self) -> str:
        return "*"


TOP = Top.TOP


@dataclass(frozen=True)
class CallSuccess:
    """The success flag returned by a low-level call or send, or its negation."""

    call: object
    positive: bool = True

    def negated(self) -> "CallSuccess":
        return CallSuccess(self.call, not self.positive)

    def __str__(self) -> str:
        return ("" if self.positive else "!") + "success"


@dataclass(frozen=True)
class Stored:
    """A value read from storage, with the external calls already made when it was read."""

    path: "StoragePath"
    epoch: frozenset[object]

    def __str__(self) -> str:
        return f"load({self.path})"


@dataclass(frozen=True)
class Unchanged:
    """The result of comparing a slot with a copy of it read before some calls."""

    path: "StoragePath"
    calls: frozenset[object]

    def __str__(self) -> str:
        return f"unchanged({self.path})"


@dataclass(frozen=True)
class Derived:
    """A value computed from storage reads."""

    paths: frozenset["StoragePath"]

    def __str__(self) -> str:
        return "f(" + ", ".join(sorted(str(p) for p in self.paths)) + ")"


SymValue = Const | Sym | Top | CallSuccess | Stored | Unchanged | Derived


def storage_dependencies(value: SymValue) -> frozenset["StoragePath"]:
    """The storage slots a value was computed from."""
    if isinstance(value, Stored):
        return frozenset({value.path})
    if isinstance(value, Derived):
        return value.paths
    return frozenset()


SENDER = "msg.sender"
# The caller of a reentrant frame when the attacker reenters from another address
OTHER_SENDER = "msg.sender'"
# The length of a storage array read from storage, and an index equal to it. Elements
# accessed at other indexes were bound-checked against the length, so they differ from
# a fresh index: pushing to an array never overwrites an element another frame uses.
LENGTH = "<length>"
FRESH_INDEX = "<fresh>"

_DISTINCT_SYMBOLS = frozenset({frozenset({SENDER, OTHER_SENDER})})


def values_may_alias(left: SymValue, right: SymValue) -> bool:
    if not isinstance(left, (Const, Sym)) or not isinstance(right, (Const, Sym)):
        return True
    if isinstance(left, Const) and isinstance(right, Const):
        return left.value == right.value
    if FRESH_INDEX in (_name(left), _name(right)):
        return _name(left) == _name(right)
    if isinstance(left, Sym) and isinstance(right, Sym):
        if left.name == right.name:
            return True
        return frozenset({left.name, right.name}) not in _DISTINCT_SYMBOLS
    return True


def _name(value: Const | Sym) -> str | None:
    return value.name if isinstance(value, Sym) else None


@dataclass(frozen=True)
class Field:
    name: str

    def __str__(self) -> str:
        return f".{self.name}"


@dataclass(frozen=True)
class Key:
    value: SymValue

    def __str__(self) -> str:
        return f"[{self.value}]"


Accessor = Field | Key


class RootKind(Enum):
    VARIABLE = "variable"
    # A state variable of another contract instance, whose address is the slot
    REMOTE = "remote"
    SLOT = "slot"
    TRANSIENT_SLOT = "transient_slot"
    ANY = "any"


@dataclass(frozen=True)
class Root:
    """Root of a storage path: a state variable, a raw transient slot or any slot."""

    kind: RootKind
    name: str
    slot: SymValue = TOP

    def __str__(self) -> str:
        if self.kind is RootKind.TRANSIENT_SLOT:
            return f"tslot({self.slot})"
        if self.kind is RootKind.SLOT:
            return f"slot({self.slot})"
        if self.kind is RootKind.REMOTE:
            return f"{self.slot}.{self.name}"
        return self.name


ANY_ROOT = Root(RootKind.ANY, "<storage>")

MAX_PATH_DEPTH = 6


@dataclass(frozen=True)
class StoragePath:
    root: Root
    accessors: tuple[Accessor, ...] = ()

    def child(self, accessor: Accessor) -> "StoragePath":
        if len(self.accessors) >= MAX_PATH_DEPTH:
            return self
        return StoragePath(self.root, self.accessors + (accessor,))

    @property
    def is_exact(self) -> bool:
        """True if the path denotes a single slot, so a constant can be stored for it."""
        if self.root.kind is RootKind.ANY:
            return False
        is_raw_slot = self.root.kind in (RootKind.SLOT, RootKind.TRANSIENT_SLOT)
        if is_raw_slot and not isinstance(self.root.slot, (Const, Sym)):
            return False
        return all(
            not isinstance(a, Key) or isinstance(a.value, (Const, Sym)) for a in self.accessors
        )

    def __str__(self) -> str:
        return str(self.root) + "".join(str(a) for a in self.accessors)


def _roots_may_alias(left: Root, right: Root) -> bool:
    if left.kind is RootKind.ANY or right.kind is RootKind.ANY:
        return True
    if left.kind is not right.kind:
        return False
    if left.kind in (RootKind.SLOT, RootKind.TRANSIENT_SLOT):
        return values_may_alias(left.slot, right.slot)
    if left.kind is RootKind.REMOTE:
        return left.name == right.name and values_may_alias(left.slot, right.slot)
    return left.name == right.name


def _accessors_may_alias(left: Accessor, right: Accessor) -> bool:
    if isinstance(left, Field) and isinstance(right, Field):
        return left.name == right.name
    if isinstance(left, Key) and isinstance(right, Key):
        return values_may_alias(left.value, right.value)
    # An array's length is stored apart from its elements
    return False


def paths_may_alias(left: StoragePath, right: StoragePath) -> bool:
    """True if the two paths may overlap (one may be a prefix of the other)."""
    if not _roots_may_alias(left.root, right.root):
        return False
    return all(
        _accessors_may_alias(a, b) for a, b in zip(left.accessors, right.accessors, strict=False)
    )
