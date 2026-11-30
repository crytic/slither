"""Abstract values: constant sets, intervals and nullness."""

from slither.analyses.dataflow.values import AbstractValue


def test_nonzero_removes_zero_from_interval_bounds() -> None:
    nonzero = AbstractValue.nonzero()
    assert AbstractValue.interval(0, 0).meet(nonzero) is None
    narrowed = AbstractValue.interval(-5, 0).meet(nonzero)
    assert narrowed is not None and (narrowed.low, narrowed.high) == (-5, -1)
