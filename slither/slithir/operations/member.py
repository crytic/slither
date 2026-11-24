from slither.core.declarations import Contract, Function, Event, SolidityVariable
from slither.core.declarations.custom_error import CustomError
from slither.core.declarations.enum import Enum
from slither.core.declarations.solidity_import_placeholder import SolidityImportPlaceHolder
from slither.core.solidity_types import ElementaryType
from slither.slithir.operations.lvalue import OperationWithLValue
from slither.slithir.utils.utils import is_valid_rvalue, RVALUE
from slither.slithir.variables.constant import Constant
from slither.slithir.variables.reference import ReferenceVariable
from slither.core.variables.variable import Variable

MemberLeft = (
    RVALUE
    | Contract
    | Enum
    | Function
    | Event
    | CustomError
    | SolidityImportPlaceHolder
    | ElementaryType
)


class Member(OperationWithLValue):
    def __init__(
        self,
        variable_left: MemberLeft,
        variable_right: Constant,
        result: ReferenceVariable,
    ) -> None:
        # Function can happen for something like
        # library FunctionExtensions {
        #     function h(function() internal _t, uint8) internal {  }
        # }
        # contract FunctionMembers {
        #     using FunctionExtensions for function();
        #
        #     function f() public {
        #         f.h(1);
        #     }
        # }
        # Can be an ElementaryType because of bytes.concat, string.concat
        assert is_valid_rvalue(variable_left) or isinstance(
            variable_left,
            (
                Contract,
                Enum,
                Function,
                Event,
                CustomError,
                SolidityImportPlaceHolder,
                ElementaryType,
            ),
        )

        assert isinstance(variable_right, Constant)
        assert isinstance(result, ReferenceVariable)
        super().__init__()
        self._variable_left: MemberLeft = variable_left
        self._variable_right = variable_right
        self._lvalue = result
        self._gas: Variable | SolidityVariable | None = None
        self._value: Variable | SolidityVariable | None = None

    @property
    def read(self) -> list[MemberLeft]:
        return [self.variable_left, self.variable_right]

    @property
    def variable_left(self) -> MemberLeft:
        return self._variable_left

    @property
    def variable_right(self) -> Constant:
        return self._variable_right

    @property
    def call_value(self) -> Variable | SolidityVariable | None:
        return self._value

    @call_value.setter
    def call_value(self, v: Variable | SolidityVariable | None) -> None:
        self._value = v

    @property
    def call_gas(self) -> Variable | SolidityVariable | None:
        return self._gas

    @call_gas.setter
    def call_gas(self, gas: Variable | SolidityVariable | None) -> None:
        self._gas = gas

    def __str__(self) -> str:
        lvalue = self.lvalue
        assert lvalue is not None
        return f"{lvalue}({lvalue.type}) -> {self.variable_left}.{self.variable_right}"
