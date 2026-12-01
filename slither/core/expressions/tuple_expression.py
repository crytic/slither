from typing import TYPE_CHECKING

from slither.core.expressions.expression import Expression

if TYPE_CHECKING:
    from slither.core.solidity_types.array_type import ArrayType


class TupleExpression(Expression):
    """A tuple `(a, b)`, or an array literal `[a, b]` when it has an `array_type` (the type of
    the array literal, None for a tuple)."""

    __slots__ = ("array_type", "expressions")

    def __init__(
        self, expressions: list[Expression | None], array_type: "ArrayType | None" = None
    ) -> None:
        assert all(isinstance(x, Expression) for x in expressions if x is not None)
        super().__init__()
        self.expressions = expressions
        self.array_type = array_type

    def __str__(self) -> str:
        expressions_str = [str(e) for e in self.expressions]
        return "(" + ",".join(expressions_str) + ")"


def unparenthesized(expression: Expression) -> Expression:
    """The expression e of `(e)`, `((e))`..."""
    while (
        isinstance(expression, TupleExpression)
        and expression.array_type is None
        and len(expression.expressions) == 1
    ):
        inner = expression.expressions[0]
        if inner is None:
            break
        expression = inner
    return expression
