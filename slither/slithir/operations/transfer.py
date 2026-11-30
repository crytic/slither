from slither.slithir.operations.call import Call
from slither.core.variables.variable import Variable
from slither.core.declarations.solidity_variables import SolidityVariable


class Transfer(Call):
    __slots__ = ("_call_value", "_destination")

    def __init__(
        self, destination: Variable | SolidityVariable, value: Variable | SolidityVariable
    ) -> None:
        assert isinstance(destination, (Variable, SolidityVariable))
        self._destination = destination
        super().__init__()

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
        return f"Transfer dest:{self.destination} {value}"
