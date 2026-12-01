from slither.core.expressions.expression import Expression


class ConditionalExpression(Expression):
    __slots__ = ("else_expression", "if_expression", "then_expression")

    def __init__(
        self,
        if_expression: Expression,
        then_expression: Expression,
        else_expression: Expression,
    ) -> None:
        assert isinstance(if_expression, Expression)
        assert isinstance(then_expression, Expression)
        assert isinstance(else_expression, Expression)
        super().__init__()
        self.if_expression = if_expression
        self.then_expression = then_expression
        self.else_expression = else_expression

    def __str__(self) -> str:
        return (
            "if "
            + str(self.if_expression)
            + " then "
            + str(self.then_expression)
            + " else "
            + str(self.else_expression)
        )
