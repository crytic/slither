import math
from typing import Any

from slither.core.expressions.expression import Expression
from slither.core.expressions.literal import Literal
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.solidity_types.type import Type
from slither.utils.integer_conversion import convert_string_to_int
from slither.visitors.expression.constants_folding import ConstantFolding


class ArrayType(Type):
    def __init__(
        self,
        t: Type,
        length: Expression | int | None,
    ) -> None:
        assert isinstance(t, Type)
        if isinstance(length, int):
            length = Literal(length, ElementaryType("uint256"))

        super().__init__()
        self._type: Type = t
        assert length is None or isinstance(length, Expression)
        self._length: Expression | None = length

        self._length_value: Literal | None = None
        if length:
            folded = (
                length
                if isinstance(length, Literal)
                else ConstantFolding(length, "uint256").result()
            )
            # The length as an int, whether it is written 3, 0x3, 3e0 or a constant folded to 3
            value = folded.converted_value
            assert not isinstance(value, bytes)
            self._length_value = Literal(convert_string_to_int(value), ElementaryType("uint256"))

    @property
    def type(self) -> Type:
        return self._type

    @property
    def is_dynamic(self) -> bool:
        return self.length is None

    @property
    def length(self) -> Expression | None:
        return self._length

    @property
    def length_value(self) -> Literal | None:
        return self._length_value

    @property
    def is_fixed_array(self) -> bool:
        return bool(self.length)

    @property
    def is_dynamic_array(self) -> bool:
        return not self.is_fixed_array

    @property
    def storage_size(self) -> tuple[int, bool]:
        if self._length_value:
            elem_size, elem_new_slot = self._type.storage_size
            length = int(self._length_value.value)
            if elem_new_slot:
                return math.ceil(elem_size / 32) * 32 * length, True
            # Packed elements never straddle slots: a slot holds 32 // elem_size of them
            per_slot = 32 // elem_size
            return math.ceil(length / per_slot) * 32, True
        return 32, True

    def __str__(self) -> str:
        if self._length:
            return str(self._type) + f"[{self._length_value!s}]"
        return str(self._type) + "[]"

    def __eq__(self, other: Any) -> bool:
        # Use type() and direct attribute access for performance
        if type(other) is not ArrayType:
            return False
        return self._type == other._type and self._length_value == other._length_value

    def __hash__(self) -> int:
        return hash(str(self))
