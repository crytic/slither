from collections.abc import Sequence
from typing import Any

from slither.core.solidity_types.type import Type
from slither.exceptions import SlitherException


class TupleType(Type):
    """The type of a tuple value: what a call returning several values returns, or `(a, b)`.

    No variable is declared with it: only SlithIR temporaries and tuple variables hold one.
    It prints as its element types separated by commas, as SlithIR printed the list of types
    it replaces (`TUPLE_0(uint256,bool) = ...`).
    """

    def __init__(self, elements: Sequence[Type]) -> None:
        assert all(isinstance(t, Type) for t in elements), elements
        super().__init__()
        self._elements: tuple[Type, ...] = tuple(elements)

    @property
    def elements(self) -> tuple[Type, ...]:
        return self._elements

    @property
    def storage_size(self) -> tuple[int, bool]:
        raise SlitherException(f"The tuple type {self} has no storage layout")

    @property
    def is_dynamic(self) -> bool:
        return any(t.is_dynamic for t in self._elements)

    def __str__(self) -> str:
        return ",".join(str(t) for t in self._elements)

    def __eq__(self, other: Any) -> bool:
        if type(other) is not TupleType:
            return False
        return self._elements == other._elements

    def __hash__(self) -> int:
        return hash(self._elements)


def type_of_values(types: Sequence[Type] | None) -> Type | None:
    """The type of a value made of values of these types, as what a call returns: None for no
    value, the type itself for one, and a tuple for more."""
    if types is None or len(types) == 0:
        return None
    if len(types) == 1:
        return types[0]
    return TupleType(types)
