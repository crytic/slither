from __future__ import annotations

from typing import TYPE_CHECKING

from slither.core.expressions.expression import Expression

if TYPE_CHECKING:
    from slither.core.solidity_types.user_defined_type import UserDefinedType


class NewContract(Expression):
    __slots__ = ("contract_type",)

    def __init__(self, contract_type: UserDefinedType) -> None:
        super().__init__()
        self.contract_type = contract_type

    @property
    def contract_name(self) -> str:
        """Return the name of the contract being created."""
        return self.contract_type.type.name

    def __str__(self) -> str:
        return "new " + self.contract_name
