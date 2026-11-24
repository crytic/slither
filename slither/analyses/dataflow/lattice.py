"""
Lattice protocol and small reusable lattices.

States are immutable values: `join` and `widen` return a new state. The solvers
represent the unreachable state (bottom) as `None`, so domains only describe
reachable states.
"""

from collections.abc import Hashable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Generic, Protocol, TypeVar

L = TypeVar("L", bound="Lattice")
K = TypeVar("K", bound=Hashable)
V = TypeVar("V", bound=Hashable)


class Lattice(Protocol):
    """A join semi-lattice with an optional widening operator."""

    def join(self: L, other: L) -> L:
        """Least upper bound of `self` and `other`."""
        ...

    def leq(self: L, other: L) -> bool:
        """Partial order: True if `self` is included in `other`."""
        ...

    def widen(self: L, other: L) -> L:
        """Upper bound that guarantees termination of ascending chains."""
        ...


def join_optional(left: L | None, right: L | None) -> L | None:
    """Join where None is the unreachable (bottom) state."""
    if left is None:
        return right
    if right is None:
        return left
    return left.join(right)


def leq_optional(left: L | None, right: L | None) -> bool:
    if left is None:
        return True
    if right is None:
        return False
    return left.leq(right)


@dataclass(eq=True)
class SetMap(Generic[K, V]):
    """Map from keys to finite sets, ordered pointwise by inclusion.

    Missing keys are the empty set. The lattice has finite height for a finite key
    and value universe, so `widen` is `join`. Instances are treated as immutable.
    """

    mapping: dict[K, frozenset[V]] = field(default_factory=dict)

    def get(self, key: K) -> frozenset[V]:
        return self.mapping.get(key, frozenset())

    def __contains__(self, key: object) -> bool:
        return key in self.mapping

    def items(self) -> Iterable[tuple[K, frozenset[V]]]:
        return self.mapping.items()

    def keys(self) -> Iterable[K]:
        return self.mapping.keys()

    def __len__(self) -> int:
        return len(self.mapping)

    def updated(self, changes: Mapping[K, frozenset[V]]) -> "SetMap[K, V]":
        """Return a copy where each key of `changes` is replaced (strong update)."""
        if not changes:
            return self
        result = dict(self.mapping)
        result.update(changes)
        return SetMap(result)

    def without(self, keys: Iterable[K]) -> "SetMap[K, V]":
        result = dict(self.mapping)
        for key in keys:
            result.pop(key, None)
        return SetMap(result)

    def join(self, other: "SetMap[K, V]") -> "SetMap[K, V]":
        if other is self or not other.mapping:
            return self
        if not self.mapping:
            return other
        result = dict(self.mapping)
        changed = False
        for key, values in other.mapping.items():
            mine = result.get(key)
            if mine is None:
                result[key] = values
                changed = True
            elif not values <= mine:
                result[key] = mine | values
                changed = True
        return SetMap(result) if changed else self

    def leq(self, other: "SetMap[K, V]") -> bool:
        if other is self:
            return True
        for key, values in self.mapping.items():
            theirs = other.mapping.get(key)
            if theirs is None:
                if values:
                    return False
            elif not values <= theirs:
                return False
        return True

    def widen(self, other: "SetMap[K, V]") -> "SetMap[K, V]":
        return self.join(other)
