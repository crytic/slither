"""
Abstract values for the value-set analysis: a reduced product of a small constant
set, an integer interval and a nullness flag.

Each component may be unknown (`None` for constants or for an interval bound,
`Nullness.UNKNOWN`). `meet` returns `None` when the two values have no common
concrete value, which the analysis uses to prune infeasible paths.
"""

from dataclasses import dataclass, replace
from enum import Enum

MAX_CONSTANTS = 8


class Nullness(Enum):
    ZERO = "zero"
    NONZERO = "non-zero"
    UNKNOWN = "unknown"

    def join(self, other: "Nullness") -> "Nullness":
        return self if self is other else Nullness.UNKNOWN

    def meet(self, other: "Nullness") -> "Nullness | None":
        if self is Nullness.UNKNOWN:
            return other
        if other is Nullness.UNKNOWN or other is self:
            return self
        return None


@dataclass(frozen=True)
class AbstractValue:
    """Concrete values described by all three components at once."""

    constants: frozenset[int] | None = None
    low: int | None = None
    high: int | None = None
    nullness: Nullness = Nullness.UNKNOWN

    @staticmethod
    def top() -> "AbstractValue":
        return TOP

    @staticmethod
    def constant(value: int) -> "AbstractValue":
        return AbstractValue(frozenset({value}), value, value, _nullness_of(value))

    @staticmethod
    def of_constants(values: frozenset[int]) -> "AbstractValue":
        if len(values) > MAX_CONSTANTS:
            return AbstractValue(None, min(values), max(values)).reduce() or TOP
        return AbstractValue(values).reduce() or TOP

    @staticmethod
    def nonzero() -> "AbstractValue":
        return NONZERO

    @staticmethod
    def interval(low: int | None, high: int | None) -> "AbstractValue":
        return AbstractValue(None, low, high).reduce() or TOP

    @property
    def is_top(self) -> bool:
        return self == TOP

    def reduce(self) -> "AbstractValue | None":
        """Propagate information between components; None if no value remains."""
        constants = self.constants
        low, high = self.low, self.high
        if constants is not None:
            constants = _filter_nullness(
                frozenset(c for c in constants if _within(c, low, high)), self.nullness
            )
            if not constants:
                return None
            low, high = min(constants), max(constants)
        if low is not None and high is not None and low > high:
            return None
        return _reduce_nullness(constants, low, high, self.nullness)

    def join(self, other: "AbstractValue") -> "AbstractValue":
        if self == other:
            return self
        constants = None
        if self.constants is not None and other.constants is not None:
            union = self.constants | other.constants
            constants = union if len(union) <= MAX_CONSTANTS else None
        low = None if self.low is None or other.low is None else min(self.low, other.low)
        high = None if self.high is None or other.high is None else max(self.high, other.high)
        return AbstractValue(constants, low, high, self.nullness.join(other.nullness))

    def widen(self, other: "AbstractValue") -> "AbstractValue":
        joined = self.join(other)
        constants = joined.constants if joined.constants == self.constants else None
        low = self.low if joined.low == self.low else None
        high = self.high if joined.high == self.high else None
        return AbstractValue(constants, low, high, joined.nullness)

    def leq(self, other: "AbstractValue") -> bool:
        if other.constants is not None and (
            self.constants is None or not self.constants <= other.constants
        ):
            return False
        if other.low is not None and (self.low is None or self.low < other.low):
            return False
        if other.high is not None and (self.high is None or self.high > other.high):
            return False
        return other.nullness is Nullness.UNKNOWN or self.nullness is other.nullness

    def meet(self, other: "AbstractValue") -> "AbstractValue | None":
        nullness = self.nullness.meet(other.nullness)
        if nullness is None:
            return None
        constants = self.constants
        if other.constants is not None:
            constants = other.constants if constants is None else constants & other.constants
        low = _max_bound(self.low, other.low)
        high = _min_bound(self.high, other.high)
        return AbstractValue(constants, low, high, nullness).reduce()

    def exclude(self, value: int) -> "AbstractValue | None":
        """Remove one concrete value (refinement of `x != value`)."""
        if self.constants is not None:
            return replace(self, constants=self.constants - {value}).reduce()
        low, high = self.low, self.high
        if low is not None and low == value:
            low = value + 1
        if high is not None and high == value:
            high = value - 1
        nullness = Nullness.NONZERO if value == 0 else self.nullness
        if nullness is Nullness.ZERO and value == 0:
            return None
        return AbstractValue(None, low, high, nullness).reduce()

    @property
    def singleton(self) -> int | None:
        if self.constants is not None and len(self.constants) == 1:
            return next(iter(self.constants))
        return None

    @property
    def label(self) -> str:
        if self.constants is not None:
            return "{" + ", ".join(str(c) for c in sorted(self.constants)) + "}"
        low = "-inf" if self.low is None else str(self.low)
        high = "+inf" if self.high is None else str(self.high)
        return f"[{low}, {high}] {self.nullness.value}"


def _reduce_nullness(
    constants: frozenset[int] | None, low: int | None, high: int | None, nullness: Nullness
) -> AbstractValue | None:
    if _excludes_zero(low, high) and nullness is not Nullness.ZERO:
        nullness = Nullness.NONZERO
    if nullness is Nullness.ZERO:
        if not _within(0, low, high):
            return None
        return AbstractValue(frozenset({0}), 0, 0, Nullness.ZERO)
    if nullness is Nullness.NONZERO and constants is None:
        low = 1 if low == 0 else low
        high = -1 if high == 0 else high
        if low is not None and high is not None and low > high:
            return None
    if constants is not None and len(constants) == 1:
        nullness = _nullness_of(next(iter(constants)))
    return AbstractValue(constants, low, high, nullness)


TOP = AbstractValue()
NONZERO = AbstractValue(nullness=Nullness.NONZERO)
BOOL = AbstractValue(frozenset({0, 1}), 0, 1)


def _nullness_of(value: int) -> Nullness:
    return Nullness.ZERO if value == 0 else Nullness.NONZERO


def _within(value: int, low: int | None, high: int | None) -> bool:
    return (low is None or value >= low) and (high is None or value <= high)


def _excludes_zero(low: int | None, high: int | None) -> bool:
    return (low is not None and low > 0) or (high is not None and high < 0)


def _filter_nullness(constants: frozenset[int], nullness: Nullness) -> frozenset[int]:
    if nullness is Nullness.ZERO:
        return constants & {0}
    if nullness is Nullness.NONZERO:
        return constants - {0}
    return constants


def _max_bound(left: int | None, right: int | None) -> int | None:
    if left is None:
        return right
    if right is None:
        return left
    return max(left, right)


def _min_bound(left: int | None, right: int | None) -> int | None:
    if left is None:
        return right
    if right is None:
        return left
    return min(left, right)
