from slither.core.variables.variable import Variable
from slither.slithir.operations.lvalue import OperationWithLValue
from slither.slithir.utils.utils import LVALUE, RVALUE, is_valid_lvalue, is_valid_rvalue


class IndexRange(OperationWithLValue[Variable]):
    """lvalue = base[start:end], a slice of a calldata array or of calldata bytes.

    A missing start is 0 and a missing end is the length of base. The slice reverts when
    start > end or end > length. The lvalue has the type of base (Slither types carry no data
    location: its Solidity type is the calldata slice of that type, e.g. "bytes calldata slice").
    """

    __slots__ = ("_base", "_end", "_start")

    def __init__(
        self,
        lvalue: LVALUE,
        base: RVALUE,
        start: RVALUE | None,
        end: RVALUE | None,
    ) -> None:
        super().__init__()
        assert is_valid_lvalue(lvalue)
        assert is_valid_rvalue(base)
        assert start is None or is_valid_rvalue(start)
        assert end is None or is_valid_rvalue(end)
        self._lvalue = lvalue
        self._base = base
        self._start = start
        self._end = end

    @property
    def read(self) -> list[RVALUE]:
        return [v for v in (self._base, self._start, self._end) if v is not None]

    @property
    def base(self) -> RVALUE:
        return self._base

    @property
    def start(self) -> RVALUE | None:
        return self._start

    @property
    def end(self) -> RVALUE | None:
        return self._end

    def __str__(self) -> str:
        start = "" if self._start is None else str(self._start)
        end = "" if self._end is None else str(self._end)
        lvalue = self.lvalue
        return f"{lvalue}({lvalue.type}) = INDEX_RANGE {self._base}[{start}:{end}]"
