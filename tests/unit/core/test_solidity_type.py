import inspect
import typing

import pytest

# Importing slither loads every Type subclass the package defines
import slither
from slither.core.solidity_types import ElementaryType, TupleType
from slither.core.solidity_types.solidity_type import _KINDS, SolidityType, as_solidity_type
from slither.core.solidity_types.type import Type
from slither.exceptions import SlitherException


def _concrete_subclasses(cls: type) -> set[type]:
    found = set()
    for sub in cls.__subclasses__():
        if not inspect.isabstract(sub):
            found.add(sub)
        found |= _concrete_subclasses(sub)
    return found


def test_every_concrete_type_is_a_kind_of_solidity_type() -> None:
    kinds = typing.get_args(SolidityType.__value__)
    defined = [t for t in _concrete_subclasses(Type) if t.__module__.startswith("slither.")]
    assert ElementaryType in defined
    uncovered = [t for t in defined if not issubclass(t, kinds)]
    assert uncovered == []


def test_as_solidity_type_accepts_every_kind() -> None:
    assert set(_KINDS) == set(typing.get_args(SolidityType.__value__))


def test_as_solidity_type_keeps_the_type() -> None:
    t = TupleType([ElementaryType("uint256"), ElementaryType("bool")])
    assert as_solidity_type(t) is t


def test_as_solidity_type_rejects_a_foreign_type() -> None:
    class PluginType(Type):
        @property
        def storage_size(self) -> tuple[int, bool]:
            return 32, False

        @property
        def is_dynamic(self) -> bool:
            return False

    with pytest.raises(SlitherException, match="PluginType"):
        as_solidity_type(PluginType())
