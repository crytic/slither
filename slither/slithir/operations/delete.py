from slither.core.variables.variable import Variable
from slither.slithir.operations.lvalue import OperationWithLValue

from slither.slithir.utils.utils import is_valid_lvalue, LVALUE


class Delete(OperationWithLValue[Variable]):
    """
    Delete has a lvalue, as it has for effect to change the value
    of its operand
    """

    __slots__ = ("_variable",)

    def __init__(
        self,
        lvalue: LVALUE,
        variable: LVALUE,
    ) -> None:
        assert is_valid_lvalue(variable)
        super().__init__()
        self._variable = variable
        self._lvalue = lvalue

    @property
    def read(
        self,
    ) -> list[LVALUE]:
        return [self.variable]

    @property
    def variable(
        self,
    ) -> LVALUE:
        return self._variable

    def __str__(self) -> str:
        return f"{self.lvalue} = delete {self.variable} "
