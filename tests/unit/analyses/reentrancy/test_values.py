"""Symbolic folding used to prune branches and recognize guards."""

from slither.analyses.access_path import CALLER, OTHER_CALLER, TOP, Const, Sym
from slither.analyses.reentrancy.values import (
    fold_binary,
)
from slither.slithir.operations import BinaryType


def test_logical_operators_short_circuit_on_unknowns() -> None:
    assert fold_binary(BinaryType.ANDAND, Const(False), TOP, False) == Const(False)
    assert fold_binary(BinaryType.OROR, TOP, Const(True), False) == Const(True)
    assert fold_binary(BinaryType.ANDAND, Const(True), TOP, False) is TOP


def test_distinct_callers_are_unequal() -> None:
    assert fold_binary(BinaryType.EQUAL, CALLER, OTHER_CALLER, False) == Const(False)
    assert fold_binary(BinaryType.EQUAL, Sym("this"), Sym("this"), False) == Const(True)
