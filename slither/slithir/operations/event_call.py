from slither.slithir.operations.call import Call
from slither.slithir.utils.utils import CallArgumentValue
from slither.slithir.variables.constant import Constant


class EventCall(Call):
    __slots__ = ("_name",)

    def __init__(self, name: str | Constant, names: list[str] | None = None) -> None:
        super().__init__(names)
        # The IR conversion passes the event name either as a str or as a string Constant
        self._name: str = str(name.value) if isinstance(name, Constant) else name
        # todo add instance of the Event

    @property
    def name(self) -> str:
        return self._name

    @property
    def read(self) -> list[CallArgumentValue]:
        return self._unroll(self.arguments)

    def __str__(self) -> str:
        args = [str(a) for a in self.arguments]
        return f"Emit {self.name}({','.join(args)})"
