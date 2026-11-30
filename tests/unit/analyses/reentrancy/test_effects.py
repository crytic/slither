"""Effect summaries computed on the shared interprocedural engine."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither
from slither.analyses.reentrancy.effects import OUTER, EffectSummaries
from slither.core.declarations import Function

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


MUTUAL = """
pragma solidity 0.8.19;
contract C {
    uint256 x;
    uint256 y;
    function f() public { g(); x = 1; }
    function g() public { (bool ok, ) = msg.sender.call(""); require(ok); f(); y = 2; }
}
"""


def _observable(summaries: EffectSummaries, function: Function) -> tuple[object, ...]:
    state = summaries.entry_summary(function, {}, OUTER)
    return (state.occurrences(), frozenset(state.calls), state.after)


def test_recursive_summaries_do_not_depend_on_the_caller_asking_first(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    """g's summary computed inside f's (where f is cut) is not reused for g on its own."""
    with slither_from_solidity_source(MUTUAL) as slither:
        contract = slither.get_contract_from_name("C")[0]
        f = contract.get_function_from_signature("f()")
        g = contract.get_function_from_signature("g()")
        assert f is not None and g is not None
        f_first = EffectSummaries()
        f_first.entry_summary(f, {}, OUTER)
        g_first = EffectSummaries()
        assert _observable(f_first, g) == _observable(g_first, g)
        assert _observable(f_first, f) == _observable(g_first, f)


REMOTE_NOOP = """
pragma solidity 0.8.19;
contract A {
    function f() external {}
}
contract B {
    A a;
    function g() external { a.f(); }
}
"""


def test_a_remote_call_writing_nothing_records_no_write(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    """Another contract's function without storage writes adds no write to the caller."""
    with slither_from_solidity_source(REMOTE_NOOP) as slither:
        contract = slither.get_contract_from_name("B")[0]
        g = contract.get_function_from_signature("g()")
        assert g is not None
        state = EffectSummaries().entry_summary(g, {}, OUTER)
        assert state.calls
        assert not state.writes
