import math
from typing import Any

from slither.core.expressions.expression import Expression
from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.type import Type


class BoundedArrayType(ArrayType):
    """
    Dynamic array with a maximum length, such as Vyper's ``DynArray[T, N]``.

    It is a dynamic array (``length`` is None): its ABI type is ``T[]``. Appending past
    ``max_length`` elements, or indexing past the current length, reverts.
    ``max_length_expression`` is the bound as written, such as a constant.
    """

    def __init__(
        self, t: Type, max_length: int, max_length_expression: Expression | None = None
    ) -> None:
        super().__init__(t, None)
        self._max_length = max_length
        self._max_length_expression = max_length_expression

    @property
    def max_length(self) -> int:
        return self._max_length

    @property
    def max_length_expression(self) -> Expression | None:
        return self._max_length_expression

    @property
    def storage_size(self) -> tuple[int, bool]:
        # Vyper stores the length followed by max_length elements, in place. Vyper does not
        # pack storage: each element starts a new slot
        elem_size, _ = self.type.storage_size
        return 32 + math.ceil(elem_size / 32) * 32 * self._max_length, True

    def __eq__(self, other: Any) -> bool:
        if type(other) is not BoundedArrayType:
            return False
        return self.type == other.type and self._max_length == other.max_length

    def __hash__(self) -> int:
        return hash((str(self), self._max_length))
