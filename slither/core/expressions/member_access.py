from slither.core.expressions.expression import Expression


class MemberAccess(Expression):
    def __init__(self, member_name: str, member_type: str | None, expression: Expression) -> None:
        assert isinstance(expression, Expression)
        super().__init__()
        # solc typeString of the member (None for some vyper members)
        self._type: str | None = member_type
        self._member_name: str = member_name
        self._expression: Expression = expression
        # The declaration the member denotes, as solc binds it (Solidity), as in `L.S` or `C.E`
        self.declaration: object | None = None

    @property
    def expression(self) -> Expression:
        return self._expression

    @property
    def member_name(self) -> str:
        return self._member_name

    @property
    def type(self) -> str | None:
        return self._type

    def __str__(self) -> str:
        return str(self.expression) + "." + self.member_name
