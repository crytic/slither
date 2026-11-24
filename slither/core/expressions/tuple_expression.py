from slither.core.expressions.expression import Expression


class TupleExpression(Expression):
    def __init__(self, expressions: list[Expression | None]) -> None:
        assert all(isinstance(x, Expression) for x in expressions if x is not None)
        super().__init__()
        self._expressions = expressions

    @property
    def expressions(self) -> list[Expression | None]:
        return self._expressions

    def __str__(self) -> str:
        expressions_str = [str(e) for e in self.expressions]
        return "(" + ",".join(expressions_str) + ")"
