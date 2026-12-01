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
    function setA(A na) external { a = na; }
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


RETURNED_POINTER = """
pragma solidity 0.8.19;
struct Store { address dest; uint256 value; }
library Lib {
    function at(Store storage self, address t) internal returns (Store storage) {
        self.dest = t;
        return self;
    }
    function put(Store storage self, uint256 v) internal { self.value = v; }
}
contract C {
    using Lib for Store;
    Store store;
    function f(address t) public { store.at(t).put(1); }
}
"""


def test_a_returned_storage_pointer_keeps_its_location(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    """forge-std's stdstore.target(..).sig(..) chains: writing through the pointer a library
    call returns writes the variable it points to, not any storage."""
    with slither_from_solidity_source(RETURNED_POINTER) as slither:
        contract = slither.get_contract_from_name("C")[0]
        f = contract.get_function_from_signature("f(address)")
        assert f is not None
        state = EffectSummaries().entry_summary(f, {}, OUTER)
        assert {str(k.path) for k in state.writes.access_keys} == {"C.store.dest", "C.store.value"}


# OpenZeppelin's Checkpoints: _unsafeAccess returns a pointer to a slot assembly computes, and
# the binary search reads through it in a loop
CHECKPOINTS = """
pragma solidity 0.8.19;
library Checkpoints {
    struct Checkpoint { uint48 key; uint208 value; }
    struct Trace { Checkpoint[] checkpoints; }
    function upperLookup(Trace storage self, uint48 key) internal view returns (uint208) {
        uint256 high = _upperBinaryLookup(self.checkpoints, key, 0, self.checkpoints.length);
        return high == 0 ? 0 : _unsafeAccess(self.checkpoints, high - 1).value;
    }
    function _upperBinaryLookup(Checkpoint[] storage self, uint48 key, uint256 low, uint256 high)
        private view returns (uint256)
    {
        while (low < high) {
            uint256 mid = (low + high) / 2;
            if (_unsafeAccess(self, mid).key > key) {
                high = mid;
            } else {
                low = mid + 1;
            }
        }
        return high;
    }
    function _unsafeAccess(Checkpoint[] storage self, uint256 pos)
        private pure returns (Checkpoint storage result)
    {
        assembly {
            mstore(0, self.slot)
            result.slot := add(keccak256(0, 0x20), pos)
        }
    }
}
contract Governor {
    using Checkpoints for Checkpoints.Trace;
    Checkpoints.Trace internal history;
    function quorum(uint48 timepoint) public view returns (uint256) {
        return history.upperLookup(timepoint);
    }
}
"""


def test_a_storage_pointer_returned_in_a_loop_is_not_written(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    """Calling _unsafeAccess again re-points the pointer the previous iteration returned: a
    view function reading checkpoints writes nothing (it was a writer of any storage, which
    made OpenZeppelin's quorum a writer of every Governor variable)."""
    with slither_from_solidity_source(CHECKPOINTS) as slither:
        contract = slither.get_contract_from_name("Governor")[0]
        f = contract.get_function_from_signature("quorum(uint48)")
        assert f is not None
        state = EffectSummaries().entry_summary(f, {}, OUTER)
        assert not state.writes.access_keys


LOAD_CHAIN = """
pragma solidity 0.8.19;
interface IHook { function hook() external; }
contract C {
    mapping(uint256 => uint256) next;
    uint256 last;
    IHook hook;
    function walk(uint256 i, uint256 n) public {
        for (uint256 k = 0; k < n; k++) {
            i = next[i];
            hook.hook();
        }
        last = i;
    }
    function setHook(IHook h) external { hook = h; }
}
"""


def test_a_loop_of_dependent_loads_terminates_with_its_provenance(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    """i = next[i] in a loop: each iterate loads a slot keyed by the previous load. The keys
    of derived values name roots, not loads (DerivedKey), so the joins stabilize, and the
    write after the loop still knows it depends on next."""
    with slither_from_solidity_source(LOAD_CHAIN) as slither:
        contract = slither.get_contract_from_name("C")[0]
        f = contract.get_function_from_signature("walk(uint256,uint256)")
        assert f is not None
        state = EffectSummaries().entry_summary(f, {}, OUTER)
        writes = [
            item for item in state.occurrences() if str(getattr(item, "path", "")) == "C.last"
        ]
        assert writes
        stale = {str(p) for w in writes for p in w.provenance.stale}
        assert any(p.startswith("C.next") for p in stale)
