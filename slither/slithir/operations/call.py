from slither.core.declarations import Function
from slither.core.variables import Variable
from slither.slithir.operations.operation import Operation
from slither.slithir.utils.utils import CallArgument


class Call(Operation):
    __slots__ = ("_arguments", "_callid", "_names")

    def __init__(self, names: list[str] | None = None) -> None:
        """
        #### Parameters
        names -
            For calls of the form f({argName1 : arg1, ...}), the names of parameters listed in call order.
            Otherwise, None.
        """
        assert (names is None) or isinstance(names, list)
        super().__init__()
        self._arguments: list[CallArgument] = []
        self._names = names
        # Only used during IR generation, to link the Argument operations (gas/value)
        self._callid: str | None = None

    @property
    def names(self) -> list[str] | None:
        """
        For calls of the form f({argName1 : arg1, ...}), the names of parameters listed in call order.
        Otherwise, None.
        """
        return self._names

    @property
    def call_id(self) -> str | None:
        return self._callid

    @call_id.setter
    def call_id(self, c: str | None) -> None:
        self._callid = c

    @property
    def arguments(self) -> list[CallArgument]:
        return self._arguments

    @arguments.setter
    def arguments(self, v: list[CallArgument]) -> None:
        self._arguments = v

    def can_reenter(self, callstack: list[Function | Variable] | None = None) -> bool:
        """
        Must be called after slithIR analysis pass
        :return: bool
        """
        return False

    def can_send_eth(self) -> bool:
        """
        Must be called after slithIR analysis pass
        :return: bool
        """
        return False
