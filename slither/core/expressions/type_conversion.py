from typing import TYPE_CHECKING

from slither.core.expressions.expression import Expression
from slither.core.solidity_types.type import Type


class TypeConversion(Expression):
    def __init__(
        self,
        expression: Expression,
        expression_type: Type,
    ) -> None:
        super().__init__()
        assert isinstance(expression, Expression)
        assert isinstance(expression_type, Type)
        self._expression: Expression = expression
        self._type: Type = expression_type

    @property
    def type(self) -> Type:
        return self._type

    @type.setter
    def type(self, new_type: Type) -> None:
        self._type = new_type

    @property
    def expression(self) -> Expression:
        return self._expression

    def __str__(self) -> str:
        return str(self.type) + "(" + str(self.expression) + ")"
