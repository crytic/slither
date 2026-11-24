"""Symbolic folding used to prune branches and recognize guards."""

from slither.analyses.access_path import CALLER, OTHER_CALLER, TOP, Const, Sym, state_path
from slither.analyses.reentrancy.values import (
    CallSuccess,
    Derived,
    Stored,
    Unchanged,
    fold_binary,
    negate,
)
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import BinaryType
from slither.slithir.operations.nop import Nop

OWNER = state_path(StateVariable())
CALL = Nop()


def test_constants_fold() -> None:
    assert fold_binary(BinaryType.NOT_EQUAL, Const(2), Const(2), False) == Const(False)
    assert fold_binary(BinaryType.GREATER, Const(3), Const(2), False) == Const(True)
    assert negate(Const(True)) == Const(False)


def test_logical_operators_short_circuit_on_unknowns() -> None:
    assert fold_binary(BinaryType.ANDAND, Const(False), TOP, False) == Const(False)
    assert fold_binary(BinaryType.OROR, TOP, Const(True), False) == Const(True)
    assert fold_binary(BinaryType.ANDAND, Const(True), TOP, False) is TOP


def test_distinct_callers_are_unequal() -> None:
    assert fold_binary(BinaryType.EQUAL, CALLER, OTHER_CALLER, False) == Const(False)
    assert fold_binary(BinaryType.EQUAL, Sym("this"), Sym("this"), False) == Const(True)


def test_attackers_are_not_privileged() -> None:
    owner = Stored(OWNER, frozenset())
    assert fold_binary(BinaryType.EQUAL, CALLER, owner, True) == Const(False)
    assert fold_binary(BinaryType.NOT_EQUAL, owner, OTHER_CALLER, True) == Const(True)
    assert isinstance(fold_binary(BinaryType.EQUAL, CALLER, owner, False), Derived)


def test_comparing_a_slot_with_an_earlier_copy() -> None:
    before = Stored(OWNER, frozenset())
    after = Stored(OWNER, frozenset({(CALL,)}))
    assert fold_binary(BinaryType.EQUAL, before, after, False) == Unchanged(
        OWNER, frozenset({(CALL,)})
    )


def test_call_success_flags() -> None:
    success = CallSuccess(CALL)
    assert negate(success) == CallSuccess(CALL, positive=False)
    assert fold_binary(BinaryType.EQUAL, success, Const(False), False) == negate(success)


def test_values_computed_from_storage_keep_their_dependencies() -> None:
    value = fold_binary(BinaryType.MULTIPLICATION, Stored(OWNER, frozenset()), Const(2), False)
    assert value == Derived(frozenset({OWNER}))
