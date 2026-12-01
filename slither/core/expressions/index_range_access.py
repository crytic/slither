from slither.core.expressions.expression import Expression


class IndexRangeAccess(Expression):
    """A slice of a calldata array or bytes: base[start:end] (both bounds are optional)."""

    __slots__ = ("base", "end", "start")

    def __init__(
        self,
        base: Expression,
        start: Expression | None,
        end: Expression | None,
    ) -> None:
        super().__init__()
        self.base = base
        self.start = start
        self.end = end

    @property
    def expressions(self) -> list[Expression]:
        """The base, then the bounds that are given."""
        return [e for e in (self.base, self.start, self.end) if e is not None]

    def __str__(self) -> str:
        start = "" if self.start is None else str(self.start)
        end = "" if self.end is None else str(self.end)
        return f"{self.base}[{start}:{end}]"
