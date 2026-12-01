from slither.core.solidity_types import ElementaryType
from slither.slithir.operations.lvalue import OperationWithLValue
from slither.slithir.utils.utils import is_valid_lvalue, is_valid_rvalue
from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.variables.variable import Variable
from slither.slithir.variables.reference import ReferenceVariable


class CodeSize(OperationWithLValue[ReferenceVariable]):
    __slots__ = ("_value",)

    def __init__(
        self,
        value: Variable | SolidityVariable,
        lvalue: ReferenceVariable,
    ) -> None:
        super().__init__()
        assert is_valid_rvalue(value)
        assert is_valid_lvalue(lvalue)
        self._value = value
        self._lvalue = lvalue
        lvalue.set_type(ElementaryType("uint256"))

    @property
    def read(self) -> list[Variable | SolidityVariable]:
        return [self._value]

    @property
    def value(self) -> Variable | SolidityVariable:
        return self._value

    def __str__(self) -> str:
        return f"{self.lvalue} -> CODESIZE {self.value}"
