from slither.core.expressions.expression import Expression


class IndexAccess(Expression):
    __slots__ = ("expression_left", "expression_right")

    def __init__(
        self,
        left_expression: Expression,
        right_expression: Expression,
    ) -> None:
        super().__init__()
        self.expression_left = left_expression
        self.expression_right = right_expression

    def __str__(self) -> str:
        return str(self.expression_left) + "[" + str(self.expression_right) + "]"
