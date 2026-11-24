from enum import Enum

from slither.slithir.utils.utils import CallArgument, CallArgumentValue
from slither.slithir.operations.operation import Operation


class ArgumentType(Enum):
    CALL = 0
    VALUE = 1
    GAS = 2
    DATA = 3


class Argument(Operation):
    def __init__(self, argument: CallArgument) -> None:
        """argument is the IR value of the argument, moved to Call.arguments by convert"""
        super().__init__()
        self._argument = argument
        self._type = ArgumentType.CALL
        self._callid: str | None = None

    @property
    def argument(self) -> CallArgument:
        return self._argument

    @property
    def call_id(self) -> str | None:
        return self._callid

    @call_id.setter
    def call_id(self, c: str | None) -> None:
        self._callid = c

    @property
    def read(self) -> list[CallArgumentValue]:
        return self._unroll([self.argument])

    def set_type(self, t: ArgumentType) -> None:
        assert isinstance(t, ArgumentType)
        self._type = t

    def get_type(self) -> ArgumentType:
        return self._type

    def __str__(self) -> str:
        call_id = "none"
        if self.call_id is not None and self.call_id != "":
            call_id = f"(id ({self.call_id}))"
        return f"ARG_{self._type.name} {self._argument!s} {call_id}"
