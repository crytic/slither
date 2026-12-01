from slither.core.expressions.expression import Expression


class MemberAccess(Expression):
    __slots__ = ("declaration", "expression", "member_name", "type")

    def __init__(self, member_name: str, member_type: str | None, expression: Expression) -> None:
        assert isinstance(expression, Expression)
        super().__init__()
        # solc typeString of the member (None for some vyper members)
        self.type = member_type
        self.member_name = member_name
        self.expression = expression
        # The declaration the member denotes, as solc binds it (Solidity), as in `L.S` or `C.E`
        self.declaration: object | None = None

    def __str__(self) -> str:
        return str(self.expression) + "." + self.member_name
