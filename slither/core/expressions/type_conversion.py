from slither.core.expressions.expression import Expression
from slither.core.solidity_types.type import Type


class TypeConversion(Expression):
    __slots__ = ("expression", "type")

    def __init__(
        self,
        expression: Expression,
        expression_type: Type,
    ) -> None:
        super().__init__()
        assert isinstance(expression, Expression)
        assert isinstance(expression_type, Type)
        self.expression = expression
        self.type = expression_type

    def __str__(self) -> str:
        return str(self.type) + "(" + str(self.expression) + ")"
