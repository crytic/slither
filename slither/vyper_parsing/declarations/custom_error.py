from __future__ import annotations

from typing import TYPE_CHECKING

from slither.core.declarations.custom_error_contract import CustomErrorContract
from slither.vyper_parsing.ast.types import AnnAssign, ErrorDef
from slither.vyper_parsing.variables.local_variable import new_local_variable

if TYPE_CHECKING:
    from slither.vyper_parsing.declarations.contract import ContractVyper


class ErrorVyper:
    """Custom error of Vyper >= 0.5: ``error E:`` with typed fields, raised by ``raise E(...)``."""

    def __init__(self, error: CustomErrorContract, error_def: ErrorDef, module: ContractVyper):
        self._error = error
        self._error.name = error_def.name
        self._fields = [x for x in error_def.body if isinstance(x, AnnAssign)]
        self._module = module

    @property
    def underlying_error(self) -> CustomErrorContract:
        return self._error

    def analyze(self) -> None:
        for field in self._fields:
            parameter = new_local_variable(
                field.target.id, field.annotation, self._module, field.src
            )
            self._error.add_parameters(parameter)
        self._error.set_solidity_sig()
        self._fields = []
