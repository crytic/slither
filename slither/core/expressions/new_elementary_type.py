from slither.core.expressions.expression import Expression
from slither.core.solidity_types.elementary_type import ElementaryType


class NewElementaryType(Expression):
    __slots__ = ("type",)

    def __init__(self, new_type: ElementaryType) -> None:
        assert isinstance(new_type, ElementaryType)
        super().__init__()
        self.type = new_type

    def __str__(self) -> str:
        return "new " + str(self.type)
