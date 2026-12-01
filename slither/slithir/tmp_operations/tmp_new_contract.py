from __future__ import annotations

from typing import TYPE_CHECKING

from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations.lvalue import OperationWithLValue
from slither.slithir.variables.temporary import TemporaryVariable

if TYPE_CHECKING:
    from slither.core.solidity_types.user_defined_type import UserDefinedType


class TmpNewContract(OperationWithLValue[Variable]):
    __slots__ = ("_call_salt", "_call_value", "_contract_type")

    def __init__(self, contract_type: UserDefinedType, lvalue: TemporaryVariable) -> None:
        super().__init__()
        self._contract_type: UserDefinedType = contract_type
        self._lvalue = lvalue
        self._call_value: Variable | SolidityVariable | None = None
        self._call_salt: Variable | SolidityVariable | None = None

    @property
    def contract_name(self) -> str:
        """Return the name of the contract being created."""
        return self._contract_type.type.name

    @property
    def contract_type(self) -> UserDefinedType:
        """Return the UserDefinedType of the contract being created."""
        return self._contract_type

    @property
    def call_value(self) -> Variable | SolidityVariable | None:
        return self._call_value

    @call_value.setter
    def call_value(self, v: Variable | SolidityVariable | None) -> None:
        self._call_value = v

    @property
    def call_salt(self) -> Variable | SolidityVariable | None:
        return self._call_salt

    @call_salt.setter
    def call_salt(self, s: Variable | SolidityVariable | None) -> None:
        self._call_salt = s

    @property
    def read(self) -> list[Variable]:
        return []

    def __str__(self) -> str:
        return f"{self.lvalue} = new {self.contract_name}"
