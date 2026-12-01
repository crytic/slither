from slither.core.declarations import (
    Event,
    Contract,
    SolidityVariable,
    SolidityVariableComposed,
    SolidityFunction,
    Structure,
)
from slither.core.declarations.custom_error import CustomError
from slither.core.variables.variable import Variable
from slither.slithir.operations.lvalue import OperationWithLValue
from slither.slithir.operations.operation import Operation
from slither.slithir.utils.utils import LVALUE
from slither.slithir.operations.member import MemberLeft

# SolidityFunction/Variable: set by convert
TmpCalled = (
    Contract
    | Variable
    | SolidityVariableComposed
    | SolidityFunction
    | Structure
    | Event
    | CustomError
    | MemberLeft
)


class TmpCall(OperationWithLValue[Variable]):
    __slots__ = (
        "_called",
        "_callid",
        "_gas",
        "_names",
        "_nbr_arguments",
        "_ori",
        "_salt",
        "_type_call",
        "_value",
        "call_default",
        "revert_on_failure",
        "skip_contract_check",
    )

    def __init__(
        self,
        called: TmpCalled,
        nbr_arguments: int,
        result: LVALUE,
        type_call: str,
        names: list[str] | None = None,
    ) -> None:
        """
        #### Parameters
        names -
            For calls of the form f({argName1 : arg1, ...}), the names of parameters listed in call order.
            Otherwise, None.
        """
        assert isinstance(
            called,
            (
                Contract,
                Variable,
                SolidityVariableComposed,
                SolidityFunction,
                Structure,
                Event,
                CustomError,
            ),
        )
        super().__init__()
        self._called: TmpCalled = called
        self._nbr_arguments = nbr_arguments
        self._type_call = type_call
        self._names = names
        self._lvalue = result
        self._ori: Operation | None = None
        self._callid: str | None = None
        self._gas: Variable | SolidityVariable | None = None
        self._value: Variable | SolidityVariable | None = None
        self._salt: Variable | SolidityVariable | None = None
        # Options of Vyper's external calls (see HighLevelCall)
        self.call_default: Variable | None = None
        self.skip_contract_check = False
        # Vyper's raw_create(..., revert_on_failure=False) (see SolidityCall)
        self.revert_on_failure = True

    @property
    def names(self) -> list[str] | None:
        """
        For calls of the form f({argName1 : arg1, ...}), the names of parameters listed in call order.
        Otherwise, None.
        """
        return self._names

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

    @property
    def call_salt(self) -> Variable | SolidityVariable | None:
        return self._salt

    @call_salt.setter
    def call_salt(self, salt: Variable | SolidityVariable | None) -> None:
        self._salt = salt

    @property
    def call_id(self) -> str | None:
        return self._callid

    @call_id.setter
    def call_id(self, c: str | None) -> None:
        self._callid = c

    @property
    def read(self) -> list[TmpCalled]:
        return [self.called]

    @property
    def called(self) -> TmpCalled:
        return self._called

    @called.setter
    def called(self, c: TmpCalled) -> None:
        self._called = c

    @property
    def nbr_arguments(self) -> int:
        return self._nbr_arguments

    @property
    def type_call(self) -> str:
        return self._type_call

    @property
    def ori(self) -> Operation | None:
        """
        The operation that produced the called value
        (ex: TmpNewContract, TmpNewArray, TmpNewElementaryType, TmpCall, Member)
        """
        return self._ori

    def set_ori(self, ori: Operation) -> None:
        self._ori = ori

    def __str__(self) -> str:
        return str(self.lvalue) + f" = TMPCALL{self.nbr_arguments} " + str(self._called)
