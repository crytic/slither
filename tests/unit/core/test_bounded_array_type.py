"""Tests for slither/core/solidity_types/bounded_array_type.py"""

from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.bounded_array_type import BoundedArrayType
from slither.core.solidity_types.elementary_type import ElementaryType


def test_storage_size_of_nested_bounded_arrays() -> None:
    inner = BoundedArrayType(ElementaryType("uint256"), 2)
    assert BoundedArrayType(inner, 3).storage_size == ((1 + 3 * 3) * 32, True)


def test_equality_with_array_types() -> None:
    uint8 = ElementaryType("uint8")
    bounded = BoundedArrayType(uint8, 3)
    assert bounded == BoundedArrayType(ElementaryType("uint8"), 3)
    assert hash(bounded) == hash(BoundedArrayType(ElementaryType("uint8"), 3))
    assert bounded != BoundedArrayType(uint8, 4)
    assert bounded != ArrayType(uint8, None)
    assert ArrayType(uint8, None) != bounded
