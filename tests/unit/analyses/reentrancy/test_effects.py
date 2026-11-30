"""Effect summaries computed on the shared interprocedural engine."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither
from slither.analyses.reentrancy.effects import OUTER, EffectSummaries
from slither.core.declarations import Function

SlitherFromSource = Callable[..., AbstractContextManager[Slither]]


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
