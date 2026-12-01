from __future__ import annotations

from typing import TYPE_CHECKING

from slither.core.variables.data_location import DataLocation
from slither.core.solidity_types.type import Type
from slither.core.variables.local_variable import LocalVariable
from slither.vyper_parsing.ast.types import ASTNode
from slither.vyper_parsing.type_parsing import parse_annotation

if TYPE_CHECKING:
    from slither.vyper_parsing.declarations.contract import ContractVyper


def new_local_variable(
    name: str, annotation: ASTNode | Type, module: ContractVyper, src: str
) -> LocalVariable:
    """
    Create a typed local variable. Vyper has no storage pointers: locals and arguments are
    always in memory (``LocalVariable.is_storage`` must be False).
    """
    variable = LocalVariable()
    variable.name = name
    variable.type = (
        annotation if isinstance(annotation, Type) else parse_annotation(annotation, module)
    )
    variable.set_location(DataLocation.MEMORY)
    variable.set_offset(src, module.underlying_contract.compilation_unit)
    return variable
