from typing import TYPE_CHECKING

from slither.core.expressions.expression import Expression

if TYPE_CHECKING:
    from slither.core.solidity_types.array_type import ArrayType


class NewArray(Expression):
    __slots__ = ("array_type",)

    def __init__(self, array_type: "ArrayType") -> None:
        super().__init__()

        from slither.core.solidity_types.array_type import ArrayType

        assert isinstance(array_type, ArrayType)
        self.array_type = array_type

    def __str__(self) -> str:
        return "new " + str(self.array_type)
