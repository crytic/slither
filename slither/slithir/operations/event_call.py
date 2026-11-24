from slither.core.variables.variable import Variable
from slither.slithir.operations.call import Call
from slither.slithir.utils.utils import CallArgumentValue
from slither.slithir.variables.constant import Constant


class EventCall(Call):
    def __init__(self, name: str | Constant) -> None:
        super().__init__()
        self._name = name
        # todo add instance of the Event

    @property
    def name(self) -> str | Constant:
        return self._name

    @property
    def read(self) -> list[CallArgumentValue]:
        return self._unroll(self.arguments)

    def __str__(self) -> str:
        args = [str(a) for a in self.arguments]
        return f"Emit {self.name}({','.join(args)})"
