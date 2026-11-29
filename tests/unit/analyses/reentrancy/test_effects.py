"""Effect summaries computed on the shared interprocedural engine."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither
from slither.analyses.reentrancy.effects import OUTER, EffectSummaries

SlitherFromSource = Callable[..., AbstractContextManager[Slither]]

HELPER = """
pragma solidity 0.8.19;
contract C {
    uint256 x;
    function helper(uint256 v) internal view returns (uint256) { return x + v; }
    function f() external { x = helper(1) + helper(1); }
}
"""


def test_summaries_are_memoized_by_the_shared_engine(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    with slither_from_solidity_source(HELPER) as slither:
        contract = slither.get_contract_from_name("C")[0]
        f = contract.get_function_from_signature("f()")
        assert f is not None
        summaries = EffectSummaries()
        first = summaries.entry_summary(f, {}, OUTER)
        computed = summaries.engine.stats.summaries
        # f, and helper(1) once: the second call reuses the summary of the first
        assert computed == 2
        assert summaries.entry_summary(f, {}, OUTER) is first
        assert summaries.engine.stats.summaries == computed
