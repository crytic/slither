from typing import Union, TYPE_CHECKING

from slither.core.solidity_types.array_type import ArrayType
from slither.slithir.operations.call import Call
from slither.slithir.utils.utils import CallArgumentValue, LVALUE
from slither.slithir.operations.lvalue import OperationWithLValue
from slither.core.variables.variable import Variable

if TYPE_CHECKING:
    from slither.slithir.variables.temporary import TemporaryVariable
    from slither.slithir.variables.temporary_ssa import TemporaryVariableSSA


class NewArray(Call, OperationWithLValue):
    def __init__(
        self,
        array_type: "ArrayType",
        lvalue: LVALUE,
    ) -> None:
        super().__init__()
        assert isinstance(array_type, ArrayType)
        self._array_type = array_type

        self._lvalue = lvalue

    @property
    def array_type(self) -> "ArrayType":
        return self._array_type

    @property
    def read(self) -> list[CallArgumentValue]:
        return self._unroll(self.arguments)

    def __str__(self) -> str:
        args = [str(a) for a in self.arguments]
        lvalue = self.lvalue
        assert lvalue is not None
        return f"{lvalue}({lvalue.type})  = new {self.array_type}({','.join(args)})"
