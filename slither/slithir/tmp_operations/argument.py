from slither.slithir.utils.utils import CallArgument, CallArgumentValue
from slither.slithir.operations.operation import Operation


class Argument(Operation):
    __slots__ = ("_argument", "_callid")

    def __init__(self, argument: CallArgument) -> None:
        """argument is the IR value of the argument, moved to Call.arguments by convert"""
        super().__init__()
        self._argument = argument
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

    def __str__(self) -> str:
        call_id = "none"
        if self.call_id is not None and self.call_id != "":
            call_id = f"(id ({self.call_id}))"
        return f"ARG_CALL {self._argument!s} {call_id}"
