from slither.core.declarations import Function
from slither.slithir.operations.call import Call
from slither.slithir.utils.utils import CallArgument, CallArgumentValue, LVALUE
from slither.slithir.operations.lvalue import OperationWithLValue
from slither.core.variables.variable import Variable
from slither.core.declarations.solidity_variables import SolidityVariable

from slither.slithir.variables.constant import Constant


class LowLevelCall(Call, OperationWithLValue):
    """
    High level message call
    """

    __slots__ = (
        "_call_gas",
        "_call_value",
        "_destination",
        "_function_name",
        "_nbr_arguments",
        "_type_call",
    )

    def __init__(
        self,
        destination: Variable | SolidityVariable,
        function_name: Constant,
        nbr_arguments: int,
        # TemporaryVariable for solc < 0.5, where low level calls only return a bool
        result: LVALUE,
        type_call: str,
    ) -> None:
        assert isinstance(destination, (Variable, SolidityVariable))
        assert isinstance(function_name, Constant)
        super().__init__()
        self._destination = destination
        self._function_name = function_name
        self._nbr_arguments = nbr_arguments
        self._type_call = type_call
        self._lvalue = result

        self._call_value: Variable | SolidityVariable | None = None
        self._call_gas: Variable | SolidityVariable | None = None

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

    @property
    def read(self) -> list[CallArgumentValue]:
        all_read: list[CallArgument | None] = [
            self.destination,
            self.call_gas,
            self.call_value,
            *self.arguments,
        ]
        # remove None
        return self._unroll([x for x in all_read if x is not None])

    def can_reenter(self, callstack: list[Function | Variable] | None = None) -> bool:
        """
        Must be called after slithIR analysis pass
        :return: bool
        """
        if self.function_name == "staticcall":
            return False
        return True

    def can_send_eth(self) -> bool:
        """
        Must be called after slithIR analysis pass
        :return: bool
        """
        return self._call_value is not None

    @property
    def destination(self) -> Variable | SolidityVariable:
        return self._destination

    @property
    def function_name(self) -> Constant:
        return self._function_name

    @property
    def nbr_arguments(self) -> int:
        return self._nbr_arguments

    @property
    def type_call(self) -> str:
        return self._type_call

    def __str__(self) -> str:
        value = ""
        gas = ""
        if self.call_value:
            value = f"value:{self.call_value}"
        if self.call_gas:
            gas = f"gas:{self.call_gas}"
        arguments = []
        if self.arguments:
            arguments = self.arguments
        lvalue = self.lvalue
        assert lvalue is not None
        return_type = lvalue.type

        if isinstance(return_type, list) and return_type:
            return_type = ",".join(str(x) for x in return_type)

        txt = "{}({}) = LOW_LEVEL_CALL, dest:{}, function:{}, arguments:{} {} {}"
        return txt.format(
            lvalue,
            return_type,
            self.destination,
            self.function_name,
            [str(x) for x in arguments],
            value,
            gas,
        )
