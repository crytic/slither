from slither.slithir.operations.lvalue import OperationWithLValue
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.variables.variable import Variable


class TmpNewElementaryType(OperationWithLValue[Variable]):
    __slots__ = ("_type",)

    def __init__(self, new_type: ElementaryType, lvalue: Variable) -> None:
        assert isinstance(new_type, ElementaryType)
        super().__init__()
        self._type: ElementaryType = new_type
        self._lvalue = lvalue

    @property
    def read(self) -> list[Variable]:
        return []

    @property
    def type(self) -> ElementaryType:
        return self._type

    def __str__(self) -> str:
        return f"{self.lvalue} = new {self._type}"
