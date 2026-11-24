from slither.core.solidity_types import FunctionType
from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations.call import Call
from slither.slithir.utils.utils import CallArgumentValue, LVALUE
from slither.slithir.operations.lvalue import OperationWithLValue
from slither.slithir.utils.utils import is_valid_lvalue
from slither.core.variables.local_variable import LocalVariable
from slither.slithir.variables.local_variable import LocalIRVariable
from slither.slithir.variables.temporary import TemporaryVariable
from slither.slithir.variables.temporary_ssa import TemporaryVariableSSA


class InternalDynamicCall(Call, OperationWithLValue):
    def __init__(
        self,
        lvalue: LVALUE | None,
        function: Variable,
        function_type: FunctionType,
    ) -> None:
        assert isinstance(function_type, FunctionType)
        assert isinstance(function, Variable)
        assert is_valid_lvalue(lvalue) or lvalue is None
        super().__init__()
        self._function: Variable = function
        self._function_type = function_type
        self._lvalue = lvalue

        self._call_value: Variable | SolidityVariable | None = None
        self._call_gas: Variable | SolidityVariable | None = None

    @property
    def read(self) -> list[CallArgumentValue]:
        return [*self._unroll(self.arguments), self.function]

    @property
    def function(self) -> Variable:
        return self._function

    @property
    def function_type(self) -> FunctionType:
        return self._function_type

    @property
    def call_value(self) -> Variable | SolidityVariable | None:
        return self._call_value

    @call_value.setter
    def call_value(self, v: Variable | SolidityVariable | None) -> None:
        self._call_value = v

    @property
    def call_gas(self) -> Variable | SolidityVariable | None:
        return self._call_gas

    @call_gas.setter
    def call_gas(self, v: Variable | SolidityVariable | None) -> None:
        self._call_gas = v

    def __str__(self) -> str:
        value = ""
        gas = ""
        args = [str(a) for a in self.arguments]
        if self.call_value:
            value = f"value:{self.call_value}"
        if self.call_gas:
            gas = f"gas:{self.call_gas}"
        if not self.lvalue:
            lvalue = ""
        elif isinstance(self.lvalue.type, (list,)):
            lvalue = f"{self.lvalue}({','.join(str(x) for x in self.lvalue.type)}) = "
        else:
            lvalue = f"{self.lvalue}({self.lvalue.type}) = "
        txt = "{}INTERNAL_DYNAMIC_CALL {}({}) {} {}"
        return txt.format(lvalue, self.function.name, ",".join(args), value, gas)
