"""Abstract values: constant sets, intervals and nullness."""

from slither.analyses.dataflow.values import BOOL, TOP, AbstractValue, Nullness


def test_reduction_between_components() -> None:
    assert AbstractValue.constant(0).nullness is Nullness.ZERO
    assert AbstractValue.interval(1, None).nullness is Nullness.NONZERO
    assert AbstractValue.of_constants(frozenset({0, 3})).nullness is Nullness.UNKNOWN
    assert TOP.exclude(0) == AbstractValue(nullness=Nullness.NONZERO)


def test_meet_detects_contradictions() -> None:
    zero = AbstractValue.constant(0)
    assert zero.meet(AbstractValue.nonzero()) is None
    assert AbstractValue.interval(5, 10).meet(AbstractValue.interval(11, None)) is None
    assert BOOL.meet(AbstractValue.constant(1)) == AbstractValue.constant(1)
    assert AbstractValue.constant(7).exclude(7) is None


def test_join_and_widening() -> None:
    small = AbstractValue.of_constants(frozenset(range(8)))
    assert small.constants is not None
    bigger = small.join(AbstractValue.constant(8))
    assert bigger.constants is None
    assert (bigger.low, bigger.high) == (0, 8)
    widened = AbstractValue.interval(0, 1).widen(AbstractValue.interval(0, 2))
    assert (widened.low, widened.high) == (0, None)
    assert AbstractValue.interval(0, 2).leq(widened)
    assert not widened.leq(AbstractValue.interval(0, 2))


def test_nonzero_removes_zero_from_interval_bounds() -> None:
    nonzero = AbstractValue.nonzero()
    assert AbstractValue.interval(0, 0).meet(nonzero) is None
    narrowed = AbstractValue.interval(-5, 0).meet(nonzero)
    assert narrowed is not None and (narrowed.low, narrowed.high) == (-5, -1)
