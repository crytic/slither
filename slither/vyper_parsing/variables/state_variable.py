from __future__ import annotations

from typing import TYPE_CHECKING

from slither.core.declarations.visibility import Visibility
from slither.core.variables.data_location import DataLocation
from slither.core.variables.state_variable import StateVariable
from slither.vyper_parsing.ast.types import ASTNode, Call, VariableDecl
from slither.vyper_parsing.expressions.expression_parsing import parse_expression
from slither.vyper_parsing.type_parsing import parse_annotation

if TYPE_CHECKING:
    from slither.vyper_parsing.declarations.contract import ContractVyper


class StateVariableVyper:
    def __init__(
        self, variable: StateVariable, declaration: VariableDecl, module: ContractVyper
    ) -> None:
        self._variable = variable
        self._declaration = declaration
        self._module = module
        variable.name = declaration.target.id
        variable.is_constant = declaration.is_constant
        variable.is_immutable = declaration.is_immutable
        variable.visibility = Visibility.PUBLIC if declaration.is_public else Visibility.INTERNAL
        if declaration.is_transient:
            variable.set_location(DataLocation.TRANSIENT)
        variable.initialized = declaration.value is not None

    @property
    def underlying_variable(self) -> StateVariable:
        return self._variable

    def analyze_constant_value(self) -> None:
        """Constants are analyzed before types, which may use them (array lengths); a struct
        constant needs the fields of its struct: it is analyzed with the other variables."""
        if self._declaration.is_constant and not _builds_struct(self._declaration.value):
            self.analyze_value()

    def analyze_type(self) -> None:
        self._variable.type = parse_annotation(self._declaration.annotation, self._module)

    def analyze_value(self) -> None:
        value = self._declaration.value
        if value is not None and self._variable.expression is None:
            context = self._module.declaration_context()
            self._variable.expression = parse_expression(value, context)


def _builds_struct(value: ASTNode | None) -> bool:
    func = value.func if isinstance(value, Call) else None
    return func is not None and func.vy_type is not None and func.vy_type.typeclass == "struct"
