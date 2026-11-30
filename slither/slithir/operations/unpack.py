from slither.core.variables.variable import Variable
from slither.slithir.operations.lvalue import OperationWithLValue
from slither.slithir.utils.utils import is_valid_lvalue, LVALUE
from slither.slithir.variables.tuple import TupleVariable
from slither.slithir.variables.tuple_ssa import TupleVariableSSA


class Unpack(OperationWithLValue[Variable]):
    __slots__ = ("_idx", "_tuple")

    def __init__(
        self,
        result: LVALUE,
        tuple_var: TupleVariable | TupleVariableSSA,
        idx: int,
    ) -> None:
        assert is_valid_lvalue(result)
        assert isinstance(tuple_var, TupleVariable)
        assert isinstance(idx, int)
        super().__init__()
        self._tuple = tuple_var
        self._idx = idx
        self._lvalue = result

    @property
    def read(self) -> list[TupleVariableSSA | TupleVariable]:
        return [self.tuple]

    @property
    def tuple(self) -> TupleVariable | TupleVariableSSA:
        return self._tuple

    @property
    def index(self) -> int:
        return self._idx

    def __str__(self) -> str:
        lvalue = self.lvalue
        return f"{lvalue}({lvalue.type})= UNPACK {self.tuple} index: {self.index} "
