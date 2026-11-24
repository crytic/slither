"""Symbolic folding used to prune branches and recognize guards."""

from slither.analyses.reentrancy.storage import (
    OTHER_SENDER,
    SENDER,
    TOP,
    CallSuccess,
    Const,
    Derived,
    Root,
    RootKind,
    StoragePath,
    Stored,
    Sym,
    Unchanged,
)
from slither.analyses.reentrancy.values import fold_binary, negate
from slither.slithir.operations import BinaryType

OWNER = StoragePath(Root(RootKind.VARIABLE, "C.owner"))


def test_constants_fold() -> None:
    assert fold_binary(BinaryType.NOT_EQUAL, Const(2), Const(2), False) == Const(False)
    assert fold_binary(BinaryType.GREATER, Const(3), Const(2), False) == Const(True)
    assert negate(Const(True)) == Const(False)


def test_logical_operators_short_circuit_on_unknowns() -> None:
    assert fold_binary(BinaryType.ANDAND, Const(False), TOP, False) == Const(False)
    assert fold_binary(BinaryType.OROR, TOP, Const(True), False) == Const(True)
    assert fold_binary(BinaryType.ANDAND, Const(True), TOP, False) is TOP


def test_distinct_callers_are_unequal() -> None:
    assert fold_binary(BinaryType.EQUAL, Sym(SENDER), Sym(OTHER_SENDER), False) == Const(False)
    assert fold_binary(BinaryType.EQUAL, Sym("this"), Sym("this"), False) == Const(True)


def test_attackers_are_not_privileged() -> None:
    owner = Stored(OWNER, frozenset())
    assert fold_binary(BinaryType.EQUAL, Sym(SENDER), owner, True) == Const(False)
    assert fold_binary(BinaryType.NOT_EQUAL, owner, Sym(OTHER_SENDER), True) == Const(True)
    assert isinstance(fold_binary(BinaryType.EQUAL, Sym(SENDER), owner, False), Derived)


def test_comparing_a_slot_with_an_earlier_copy() -> None:
    before = Stored(OWNER, frozenset())
    after = Stored(OWNER, frozenset({"call"}))
    assert fold_binary(BinaryType.EQUAL, before, after, False) == Unchanged(
        OWNER, frozenset({"call"})
    )


def test_call_success_flags() -> None:
    success = CallSuccess("call")
    assert negate(success) == CallSuccess("call", positive=False)
    assert fold_binary(BinaryType.EQUAL, success, Const(False), False) == negate(success)


def test_values_computed_from_storage_keep_their_dependencies() -> None:
    value = fold_binary(BinaryType.MULTIPLICATION, Stored(OWNER, frozenset()), Const(2), False)
    assert value == Derived(frozenset({OWNER}))
