"""
This expression does nothing, if a contract used it, its probably a bug
"""

from slither.core.expressions.expression import Expression
from slither.core.solidity_types.type import Type


class ElementaryTypeNameExpression(Expression):
    __slots__ = ("type",)

    def __init__(self, t: Type) -> None:
        assert isinstance(t, Type)
        super().__init__()
        self.type = t

    def __str__(self) -> str:
        return str(self.type)
