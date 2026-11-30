"""
Access paths: the one representation of memory and storage locations shared by the
analyses (data dependency, reentrancy, storage pointers).

A path is a root followed by steps, such as `C.s.balances[msg.sender].amount`.

Roots:
- `StateRoot`: a state variable of the analysed contract;
- `ParamRoot`: what a reference parameter of a function points to, a placeholder that
  callers replace by the location of their argument (`AccessPath.rebase`);
- `LocalRoot`: a memory variable of the analysed function (a local, a tuple);
- `AllocRoot`: the memory objects an allocation site creates (`new`, a struct or array
  literal, a memory declaration, a copy from storage or calldata, decoded return data);
- `RemoteRoot`: a state variable of another contract instance, keyed by that instance;
- `SlotRoot`: a raw `sstore`/`tstore` slot;
- `GhostRoot`: storage that the compiler manages, such as Vyper's reentrancy lock;
- `ANY_ROOT`: some unknown storage location.

Steps: a struct `Field`, the `Element` of an array or mapping at a key, or an array's
`LENGTH`. Keys are symbolic: a constant (`Const`), a symbol fixed during a call frame
(`Sym`: msg.sender, this, a parameter at entry), the index at the array's current
length where `push` writes (`FRESH`), an unknown key (`TOP`), an `Opaque` value a
client computed but cannot compare (it may be anything; it keeps the client's value
only to tell paths apart), or a `Hashed` keccak256 result, which may be any key but a
constant, nor a hash of a provably different input (`HashInput`).

Paths are bounded to `MAX_DEPTH` steps: extending a path past it widens the path to
its prefix, marked `truncated`, which then stands for every location below it.

Queries: `may_alias` (the two paths may overlap: one may be a prefix of the other),
`is_prefix_of` (syntactic containment, used for strong updates) and `is_precise` (the
path denotes one location at a program point, so a write through it is a strong update).
"""

from collections.abc import Hashable
from dataclasses import dataclass, field
from enum import Enum

from slither.core.declarations.function import Function
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable

MAX_DEPTH = 6

# region Keys

ConstValue = int | bool | str


@dataclass(frozen=True)
class Const:
    value: ConstValue

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True)
class Sym:
    """A value fixed for the whole call frame, such as msg.sender or a parameter at entry."""

    name: str

    def __str__(self) -> str:
        return self.name


class Top(Enum):
    TOP = "TOP"

    def __str__(self) -> str:
        return "*"


TOP = Top.TOP


class Fresh(Enum):
    """The index equal to an array's length, where `push` writes.

    Elements accessed at any other index were bound-checked against the length, so they
    differ from it: a push never overwrites an element another access uses."""

    FRESH = "<fresh>"

    def __str__(self) -> str:
        return self.value


FRESH = Fresh.FRESH


@dataclass(frozen=True)
class Opaque:
    """A key a client computed (e.g. from a storage load): it may be any value."""

    value: Hashable

    def __str__(self) -> str:
        return str(self.value)


@dataclass(frozen=True)
class Hashed:
    """The result of keccak256 at `site`: a hashed storage slot (mapping and dynamic array
    elements, ERC-7201 namespaces, transient maps). It is not a small constant or a constant
    the code names: a keccak256 collision with one is cryptographically negligible, which is
    how solc lays out storage. Arithmetic on it is an unknown key again."""

    site: Hashable

    def __str__(self) -> str:
        return "keccak256(..)"


@dataclass(frozen=True)
class HashInput:
    """What a keccak256 hashed, when known: the length of its input and the bytes known to be
    constant there (None for an unknown byte). Two inputs of different lengths, or with
    different constant bytes at one position, have different hashes."""

    site: Hashable
    length: int
    data: tuple[int | None, ...]

    def differs_from(self, other: "HashInput") -> bool:
        if self.length != other.length:
            return True
        return any(
            mine is not None and theirs is not None and mine != theirs
            for mine, theirs in zip(self.data, other.data, strict=True)
        )


def _distinct_hashes(left: "Key", right: "Key") -> bool:
    if not isinstance(left, Hashed) or not isinstance(right, Hashed):
        return False
    mine, theirs = left.site, right.site
    return (
        isinstance(mine, HashInput) and isinstance(theirs, HashInput) and mine.differs_from(theirs)
    )


Key = Const | Sym | Fresh | Top | Opaque | Hashed

CALLER = Sym("msg.sender")
# The caller of another frame, known to be a different address than CALLER (an attacker
# reentering from a second account, or another user's transaction)
OTHER_CALLER = Sym("msg.sender'")

_DISTINCT_SYMBOLS = frozenset({frozenset({CALLER.name, OTHER_CALLER.name})})


def constant_key(value: object) -> Key:
    """Key of a SlithIR constant's value."""
    if isinstance(value, (bool, int, str)):
        return Const(value)
    return TOP


def is_precise_key(key: Key) -> bool:
    return isinstance(key, (Const, Sym, Fresh))


def _hashed_and_constant(left: Key, right: Key) -> bool:
    return isinstance(left, Hashed) and isinstance(right, Const)


def keys_may_alias(left: Key, right: Key) -> bool:
    if left == right:
        return True
    if _hashed_and_constant(left, right) or _hashed_and_constant(right, left):
        return False
    if _distinct_hashes(left, right):
        return False
    if not is_precise_key(left) or not is_precise_key(right):
        return True
    if isinstance(left, Fresh) or isinstance(right, Fresh):
        return False
    if isinstance(left, Const) and isinstance(right, Const):
        return False
    if isinstance(left, Sym) and isinstance(right, Sym):
        return frozenset({left.name, right.name}) not in _DISTINCT_SYMBOLS
    return True


# endregion
# region Roots


@dataclass(frozen=True)
class StateRoot:
    variable: StateVariable

    def __str__(self) -> str:
        return self.variable.canonical_name


@dataclass(frozen=True)
class ParamRoot:
    """What reference parameter `index` of `function` points to."""

    function: Function
    index: int

    def __str__(self) -> str:
        params = self.function.parameters
        name = params[self.index].name if self.index < len(params) else f"arg{self.index}"
        return f"{self.function.name}.{name}"


@dataclass(frozen=True)
class LocalRoot:
    """A memory variable of the analysed function: a local or a tuple."""

    variable: Variable

    def __str__(self) -> str:
        return str(self.variable.name)


@dataclass(frozen=True)
class AllocRoot:
    """Every memory object created at `site`, an operation or a declared variable.

    One site may create several objects (in a loop), so writes through it are weak."""

    site: Hashable
    label: str = field(compare=False, default="")

    def __str__(self) -> str:
        return f"alloc({self.label or self.site})"


@dataclass(frozen=True)
class RemoteRoot:
    """`variable` in the storage of the contract instance at address `instance`."""

    variable: StateVariable
    instance: Key

    def __str__(self) -> str:
        return f"{self.instance}.{self.variable.canonical_name}"


@dataclass(frozen=True)
class SlotRoot:
    """A raw storage slot (`sstore`/`sload`), or a transient one (`tstore`/`tload`)."""

    slot: Key
    transient: bool = False

    def __str__(self) -> str:
        return f"{'tslot' if self.transient else 'slot'}({self.slot})"


@dataclass(frozen=True)
class GhostRoot:
    """Storage the compiler manages, not declared in the source."""

    name: str

    def __str__(self) -> str:
        return self.name


class AnyRoot(Enum):
    ANY = "<storage>"

    def __str__(self) -> str:
        return self.value


ANY_ROOT = AnyRoot.ANY

Root = StateRoot | ParamRoot | LocalRoot | AllocRoot | RemoteRoot | SlotRoot | GhostRoot | AnyRoot


def _is_precise_root(root: Root) -> bool:
    if isinstance(root, (AnyRoot, AllocRoot)):
        return False
    if isinstance(root, SlotRoot):
        return isinstance(root.slot, (Const, Sym))
    if isinstance(root, RemoteRoot):
        return is_precise_key(root.instance)
    return True


_KEYED_ROOTS = (SlotRoot, RemoteRoot)


def roots_may_alias(left: Root, right: Root) -> bool:
    """Distinct variables never alias; parameter roots stand apart from every other root
    since callers substitute them (`AccessPath.rebase`) before comparing."""
    if left == right or left is ANY_ROOT or right is ANY_ROOT:
        return True
    if type(left) is not type(right) or type(left) not in _KEYED_ROOTS:
        return False
    if isinstance(left, SlotRoot) and isinstance(right, SlotRoot):
        return left.transient == right.transient and keys_may_alias(left.slot, right.slot)
    if isinstance(left, RemoteRoot) and isinstance(right, RemoteRoot):
        return left.variable == right.variable and keys_may_alias(left.instance, right.instance)
    return False


# endregion
# region Steps


@dataclass(frozen=True)
class Field:
    name: str

    def __str__(self) -> str:
        return f".{self.name}"


@dataclass(frozen=True)
class Element:
    """The element of an array or mapping at `key`."""

    key: Key

    def __str__(self) -> str:
        return f"[{self.key}]"


class Length(Enum):
    """The length of an array, stored apart from its elements."""

    LENGTH = ".length"

    def __str__(self) -> str:
        return self.value


LENGTH = Length.LENGTH

Step = Field | Element | Length
ANY_ELEMENT = Element(TOP)


def steps_may_alias(left: Step, right: Step) -> bool:
    if left == right:
        return True
    if isinstance(left, Element) and isinstance(right, Element):
        return keys_may_alias(left.key, right.key)
    return False


# endregion


@dataclass(frozen=True)
class AccessPath:
    root: Root
    steps: tuple[Step, ...] = ()
    # The path was widened at MAX_DEPTH: it stands for every location below its steps
    truncated: bool = False
    # Paths are hashed far more often than built (sets of accesses, fact maps)
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_hash", hash((self.root, self.steps, self.truncated)))

    def __hash__(self) -> int:
        return self._hash

    def extend(self, step: Step) -> "AccessPath":
        if self.truncated or len(self.steps) >= MAX_DEPTH:
            return AccessPath(self.root, self.steps, True)
        return AccessPath(self.root, self.steps + (step,))

    def extend_all(self, steps: tuple[Step, ...]) -> "AccessPath":
        path = self
        for step in steps:
            path = path.extend(step)
        return path

    def rebase(self, base: "AccessPath") -> "AccessPath":
        """Replace this path's root by the path `base` (a parameter root by an argument)."""
        path = base.extend_all(self.steps)
        if self.truncated:
            return AccessPath(path.root, path.steps, True)
        return path

    @property
    def is_precise(self) -> bool:
        """True if the path denotes a single location (strong updates allowed)."""
        if self.truncated or not _is_precise_root(self.root):
            return False
        return all(not isinstance(s, Element) or is_precise_key(s.key) for s in self.steps)

    def is_prefix_of(self, other: "AccessPath") -> bool:
        if self.root != other.root or len(self.steps) > len(other.steps):
            return False
        return other.steps[: len(self.steps)] == self.steps

    def may_alias(self, other: "AccessPath") -> bool:
        """True if the two paths may denote overlapping locations."""
        if not roots_may_alias(self.root, other.root):
            return False
        for mine, theirs in zip(self.steps, other.steps, strict=False):
            if not steps_may_alias(mine, theirs):
                return False
        return True

    def __str__(self) -> str:
        suffix = "..." if self.truncated else ""
        return str(self.root) + "".join(str(s) for s in self.steps) + suffix


def state_path(variable: StateVariable) -> AccessPath:
    return AccessPath(StateRoot(variable))


def param_path(function: Function, index: int) -> AccessPath:
    return AccessPath(ParamRoot(function, index))


ANY_PATH = AccessPath(ANY_ROOT)
