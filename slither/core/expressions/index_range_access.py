from slither.core.expressions.expression import Expression


class IndexRangeAccess(Expression):
    """A slice of a calldata array or bytes: base[start:end] (both bounds are optional)."""

    def __init__(
        self,
        base: Expression,
        start: Expression | None,
        end: Expression | None,
    ) -> None:
        super().__init__()
        self._base = base
        self._start = start
        self._end = end

    @property
    def base(self) -> Expression:
        return self._base

    @property
    def start(self) -> Expression | None:
        return self._start

    @property
    def end(self) -> Expression | None:
        return self._end

    @property
    def expressions(self) -> list[Expression]:
        """The base, then the bounds that are given."""
        return [e for e in (self._base, self._start, self._end) if e is not None]

    def __str__(self) -> str:
        start = "" if self._start is None else str(self._start)
        end = "" if self._end is None else str(self._end)
        return f"{self._base}[{start}:{end}]"
