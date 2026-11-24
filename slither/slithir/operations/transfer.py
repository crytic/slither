from slither.slithir.operations.call import Call
from slither.slithir.utils.utils import RVALUE
from slither.core.variables.variable import Variable
from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.variables.local_variable import LocalVariable
from slither.slithir.variables.constant import Constant
from slither.slithir.variables.local_variable import LocalIRVariable


class Transfer(Call):
    def __init__(self, destination: Variable | SolidityVariable, value: RVALUE) -> None:
        assert isinstance(destination, (Variable, SolidityVariable))
        self._destination = destination
        super().__init__()

        self._call_value = value

    def can_send_eth(self) -> bool:
        return True

    @property
    def call_value(self) -> RVALUE:
        return self._call_value

    @property
    def read(self) -> list[Variable | SolidityVariable]:
        return [self.destination, self.call_value]

    @property
    def destination(self) -> Variable | SolidityVariable:
        return self._destination

    def __str__(self):
        value = f"value:{self.call_value}"
        return f"Transfer dest:{self.destination} {value}"
