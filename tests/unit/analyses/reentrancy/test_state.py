"""The abstract domain: join and composition of callee summaries."""

from slither.analyses.reentrancy.state import (
    Access,
    AccessKind,
    CallFlags,
    CallSiteId,
    EffectState,
)
from slither.analyses.access_path import Const, state_path
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations.nop import Nop

X = state_path(StateVariable())
LOCK = state_path(StateVariable())
FLAGS = CallFlags(callback=True, limited_gas=False, sends_eth=False)
CALL: CallSiteId = (Nop(),)


def test_unreachable_state_is_neutral() -> None:
    state = EffectState()
    other = EffectState(reachable=True, facts={LOCK: Const(True)})
    assert state.join(other)
    assert state.facts == {LOCK: Const(True)}
    assert not state.join(EffectState())


def test_a_callee_keeps_the_order_of_its_call_and_write() -> None:
    """crytic/slither#2544: the caller reads x, the callee calls out then writes x.

    The previous domain merged a callee into the calling node, so the call and the write
    were recorded at the same point and the read in the caller was never matched.
    """
    callee = EffectState(reachable=True)
    callee.add_call(CALL, FLAGS, frozenset())
    callee.add_accesses(frozenset({Access(X, (), AccessKind.WRITE)}), frozenset())
    caller = EffectState(reachable=True)
    caller.add_accesses(frozenset({Access(X, (), AccessKind.READ)}), frozenset())
    caller.append(callee, None)
    assert {k.path for k in caller.calls[CALL].reads_before.access_keys} == {X}
    assert {a.path for a in caller.after[CALL].writes} == {X}
