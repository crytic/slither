"""Effect summaries computed on the shared interprocedural engine."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither
from slither.analyses.reentrancy.effects import OUTER, EffectSummaries
from slither.analyses.reentrancy.hazards import reentrancy_hazards

SlitherFromSource = Callable[..., AbstractContextManager[Slither]]

MUTUAL = """
pragma solidity 0.8.19;
contract B {
    A a;
    uint256 y;
    function g() external { y = 1; a.f(); }
}
contract A {
    B b;
    uint256 x;
    function f() external { x = 1; b.g(); x = 2; }
}
"""

CURSOR = """
pragma solidity 0.8.19;
contract Slots {
    struct Cursor { uint256 length; }
    Cursor cursor;
    uint256[] slots;

    function claim() external {
        uint256 amount = slots[cursor.length];
        (bool ok, ) = msg.sender.call{value: amount}("");
        require(ok);
        slots[cursor.length] = 0;
    }

    function set(uint256 i, uint256 amount) external {
        slots[i] = amount;
    }
}
"""

HELPER = """
pragma solidity 0.8.19;
contract C {
    uint256 x;
    function helper(uint256 v) internal view returns (uint256) { return x + v; }
    function f() external { x = helper(1) + helper(1); }
}
"""


def test_contracts_calling_each_other_terminate(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    """A.f calls B.g, which calls A.f back: the remote summaries used to recurse forever,
    each one in a new engine that did not see the summaries already being computed."""
    with slither_from_solidity_source(MUTUAL) as slither:
        hazards = reentrancy_hazards(slither.compilation_units[0])
        benign = {
            (function.name, str(access.path))
            for function, by_call in hazards.items()
            for hazard in by_call.values()
            for access in hazard.benign_writes
        }
        assert ("f", "A.x") in benign


def test_a_struct_field_named_length_is_not_an_array_length(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    """cursor.length is a stored field, not the length of slots: slots[cursor.length] is
    not where push writes, so set() can overwrite it while claim() pays out."""
    with slither_from_solidity_source(CURSOR) as slither:
        hazards = reentrancy_hazards(slither.compilation_units[0])
        stale = {
            (function.name, target.name)
            for function, by_call in hazards.items()
            for hazard in by_call.values()
            for targets in hazard.stale_writes.values()
            for target in targets
        }
        assert ("claim", "set") in stale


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
