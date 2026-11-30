from typing import TYPE_CHECKING, Optional, Union

from slither.core.declarations.contract_level import ContractLevel
from slither.core.declarations.top_level import TopLevel
from slither.core.expressions.expression import Expression
from slither.core.variables.variable import Variable


if TYPE_CHECKING:
    from slither.core.declarations.dispatch import DispatchSite
    from slither.core.solidity_types.type import Type
    from slither.core.declarations import (
        Contract,
        CustomError,
        Enum,
        Event,
        Function,
        SolidityFunction,
        SolidityVariable,
        Structure,
    )
    from slither.core.solidity_types.type_alias import TypeAlias
    from slither.solc_parsing.yul.evm_functions import YulBuiltin


# Function, Event, Enum, Structure, CustomError and TypeAlias are listed for the parsers' sake:
# concrete instances are always TopLevel or ContractLevel subclasses
IdentifierValue = Union[
    Variable,
    "TopLevel",
    "ContractLevel",
    "Contract",
    "SolidityVariable",
    "SolidityFunction",
    "YulBuiltin",
    "Function",
    "Event",
    "Enum",
    "Structure",
    "CustomError",
    "TypeAlias",
]


class Identifier(Expression):
    def __init__(
        self,
        value: "IdentifierValue",
    ) -> None:
        super().__init__()

        from slither.core.declarations import Contract, SolidityVariable, SolidityFunction
        from slither.solc_parsing.yul.evm_functions import YulBuiltin

        assert isinstance(
            value,
            (
                Variable,
                TopLevel,
                ContractLevel,
                Contract,
                SolidityVariable,
                SolidityFunction,
                YulBuiltin,
            ),
        )

        self._value: IdentifierValue = value
        self._type: Type | None = None
        # The binding-invariant form of value when it is a contract's function or modifier
        self.dispatch: DispatchSite | None = None

    @property
    def type(self) -> Optional["Type"]:
        return self._type

    @type.setter
    def type(self, new_type: "Type") -> None:
        self._type = new_type

    @property
    def value(self) -> "IdentifierValue":
        return self._value

    def __str__(self) -> str:
        return str(self._value)

    @property
    def expression(self) -> "Identifier":
        return self
