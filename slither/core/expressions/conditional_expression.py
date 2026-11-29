from slither.core.expressions.expression import Expression


class ConditionalExpression(Expression):
    def __init__(
        self,
        if_expression: Expression,
        then_expression: Expression,
        else_expression: Expression,
        *,
        short_circuit: bool = False,
    ) -> None:
        """short_circuit: the lowering of `a && b` (`a ? b : false`) or `a || b`
        (`a ? true : b`), not a conditional written in the source"""
        assert isinstance(if_expression, Expression)
        assert isinstance(then_expression, Expression)
        assert isinstance(else_expression, Expression)
        super().__init__()
        self._if_expression: Expression = if_expression
        self._then_expression: Expression = then_expression
        self._else_expression: Expression = else_expression
        self._short_circuit = short_circuit

    @property
    def short_circuit(self) -> bool:
        return self._short_circuit

    @property
    def expressions(self) -> list[Expression]:
        return [self._if_expression, self._then_expression, self._else_expression]

    @property
    def if_expression(self) -> Expression:
        return self._if_expression

    @property
    def else_expression(self) -> Expression:
        return self._else_expression

    @property
    def then_expression(self) -> Expression:
        return self._then_expression

    def __str__(self) -> str:
        return (
            "if "
            + str(self._if_expression)
            + " then "
            + str(self._then_expression)
            + " else "
            + str(self._else_expression)
        )
