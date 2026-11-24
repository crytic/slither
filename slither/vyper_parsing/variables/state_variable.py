from __future__ import annotations

from typing import TYPE_CHECKING

from slither.core.variables.state_variable import StateVariable
from slither.vyper_parsing.ast.types import VariableDecl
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
        variable.visibility = "public" if declaration.is_public else "internal"
        if declaration.is_transient:
            variable.set_location("transient")
        variable.initialized = declaration.value is not None

    @property
    def underlying_variable(self) -> StateVariable:
        return self._variable

    def analyze_constant_value(self) -> None:
        if self._declaration.is_constant:
            self.analyze_value()

    def analyze_type(self) -> None:
        self._variable.type = parse_annotation(self._declaration.annotation, self._module)

    def analyze_value(self) -> None:
        value = self._declaration.value
        if value is not None and self._variable.expression is None:
            context = self._module.declaration_context()
            self._variable.expression = parse_expression(value, context)
