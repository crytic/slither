from slither.core.expressions.expression import Expression


class IndexAccess(Expression):
    def __init__(
        self,
        left_expression: Expression,
        right_expression: Expression,
    ) -> None:
        super().__init__()
        self._expressions: list[Expression] = [left_expression, right_expression]

    @property
    def expressions(self) -> list["Expression"]:
        return self._expressions

    @property
    def expression_left(self) -> "Expression":
        return self._expressions[0]

    @property
    def expression_right(self) -> "Expression":
        return self._expressions[1]

    def __str__(self) -> str:
        return str(self.expression_left) + "[" + str(self.expression_right) + "]"
