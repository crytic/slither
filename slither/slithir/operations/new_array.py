from slither.core.solidity_types.array_type import ArrayType
from slither.slithir.operations.call import Call
from slither.slithir.utils.utils import CallArgumentValue, LVALUE
from slither.core.variables.variable import Variable
from slither.slithir.operations.lvalue import OperationWithLValue


class NewArray(Call, OperationWithLValue[Variable]):
    __slots__ = ("_array_type",)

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
        return f"{lvalue}({lvalue.type})  = new {self.array_type}({','.join(args)})"
