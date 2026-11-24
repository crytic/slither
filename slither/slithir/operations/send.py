from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations.call import Call
from slither.slithir.operations.lvalue import OperationWithLValue
from slither.slithir.utils.utils import is_valid_lvalue, LVALUE
from slither.slithir.variables.temporary import TemporaryVariable


class Send(Call, OperationWithLValue):
    def __init__(
        self,
        destination: Variable | SolidityVariable,
        value: Variable | SolidityVariable,
        result: LVALUE,
    ) -> None:
        assert is_valid_lvalue(result)
        assert isinstance(destination, (Variable, SolidityVariable))
        super().__init__()
        self._destination = destination
        self._lvalue = result

        self._call_value = value

    def can_send_eth(self) -> bool:
        return True

    @property
    def call_value(self) -> Variable | SolidityVariable:
        return self._call_value

    @property
    def read(self) -> list[Variable | SolidityVariable]:
        return [self.destination, self.call_value]

    @property
    def destination(self) -> Variable | SolidityVariable:
        return self._destination

    def __str__(self) -> str:
        value = f"value:{self.call_value}"
        return str(self.lvalue) + f" = SEND dest:{self.destination} {value}"


#
