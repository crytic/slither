"""Tests for transitive closure computation in data dependency analysis."""

from copy import deepcopy
from typing import Any


def run_transitive_closure(deps: dict[Any, set[Any]]) -> dict[Any, set[Any]]:
    """Run the worklist algorithm for testing."""
    from slither.analyses.data_dependency.data_dependency import _compute_transitive_closure

    deps = deepcopy(deps)
    _compute_transitive_closure(deps)
    return deps


class TestTransitiveClosureCorrectness:
    """Test correctness of transitive closure implementation."""

    def test_idempotent(self) -> None:
        """Running twice should give same result."""
        deps = {"A": {"B"}, "B": {"C"}, "C": {"D"}, "D": set()}
        result1 = run_transitive_closure(deps)
        result2 = run_transitive_closure(result1)
        assert result1 == result2
