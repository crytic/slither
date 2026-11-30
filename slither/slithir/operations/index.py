from slither.core.declarations import SolidityVariableComposed
from slither.core.variables.variable import Variable
from slither.core.variables.top_level_variable import TopLevelVariable
from slither.slithir.operations.lvalue import OperationWithLValue
from slither.slithir.utils.utils import is_valid_lvalue, is_valid_rvalue, RVALUE
from slither.slithir.variables.reference import ReferenceVariable


class Index(OperationWithLValue):
    __slots__ = ("_variable_left", "_variable_right")

    def __init__(
        self,
        result: ReferenceVariable,
        left_variable: Variable | SolidityVariableComposed,
        right_variable: RVALUE,
    ) -> None:
        super().__init__()
        assert (
            is_valid_lvalue(left_variable)
            or left_variable == SolidityVariableComposed("msg.data")
            or isinstance(left_variable, TopLevelVariable)
        )
        assert is_valid_rvalue(right_variable)
        assert isinstance(result, ReferenceVariable)
        self._variable_left = left_variable
        self._variable_right = right_variable
        self._lvalue = result

    @property
    def read(self) -> list[Variable | SolidityVariableComposed | RVALUE]:
        return list(self.variables)

    @property
    def variables(self) -> list[Variable | SolidityVariableComposed | RVALUE]:
        return [self._variable_left, self._variable_right]

    @property
    def variable_left(self) -> Variable | SolidityVariableComposed:
        return self._variable_left

    @property
    def variable_right(self) -> RVALUE:
        return self._variable_right

    def __str__(self) -> str:
        lvalue = self.lvalue
        assert lvalue is not None
        return f"{lvalue}({lvalue.type}) -> {self.variable_left}[{self.variable_right}]"
