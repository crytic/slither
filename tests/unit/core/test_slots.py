"""The IR, CFG and expression objects declare __slots__: an instance has no __dict__."""

import importlib
import pathlib

import pytest

import slither
from slither.core.cfg.node import Node
from slither.core.expressions.expression import Expression
from slither.core.source_mapping.source_mapping import Source
from slither.core.variables.variable import Variable
from slither.slithir.operations.operation import Operation
from slither.slithir.operations.binary import Binary, BinaryType
from slither.slithir.operations.high_level_call import HighLevelCall
from slither.slithir.variables.constant import Constant
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.variables.local_variable import LocalVariable


def _import_ir_modules() -> None:
    """Import every module that can define a subclass of the slotted roots."""
    root = pathlib.Path(slither.__path__[0])
    for package in ("core", "slithir"):
        for path in sorted((root / package).rglob("*.py")):
            parts = ("slither", *path.relative_to(root).with_suffix("").parts)
            importlib.import_module(".".join(parts).removesuffix(".__init__"))


def _subclasses(cls: type) -> list[type]:
    found = [cls]
    for sub in cls.__subclasses__():
        found += _subclasses(sub)
    return found


_import_ir_modules()
_SLOTTED = sorted(
    {
        cls
        for root in (Expression, Node, Operation, Variable, Source)
        for cls in _subclasses(root)
        if cls.__module__.startswith("slither.")
    },
    key=lambda cls: f"{cls.__module__}.{cls.__qualname__}",
)


@pytest.mark.parametrize("cls", _SLOTTED, ids=lambda cls: cls.__qualname__)
def test_no_instance_dict(cls: type) -> None:
    owners = [k.__qualname__ for k in cls.__mro__ if "__dict__" in vars(k) and k is not object]
    assert not owners, f"{cls.__qualname__} gets a __dict__ from {owners}: declare __slots__"


def test_attributes_lists_the_set_slots() -> None:
    left = Constant("1")
    right = Constant("2")
    lvalue = LocalVariable()
    lvalue.set_type(ElementaryType("uint256"))
    ir = Binary(lvalue, left, right, BinaryType.ADDITION)
    attributes = dict(ir.attributes())
    assert attributes["_lvalue"] is lvalue
    assert attributes["_variables"] == [left, right]
    assert attributes["_type"] is BinaryType.ADDITION
    assert "_ssa_results" in attributes


def test_attributes_skip_unset_slots() -> None:
    names = [name for name, _ in HighLevelCall.__new__(HighLevelCall).attributes()]
    assert names == []
