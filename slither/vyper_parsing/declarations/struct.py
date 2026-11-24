from __future__ import annotations

from typing import TYPE_CHECKING

from slither.core.declarations.structure import Structure
from slither.core.variables.structure_variable import StructureVariable
from slither.vyper_parsing.ast.types import AnnAssign, StructDef
from slither.vyper_parsing.type_parsing import parse_annotation

if TYPE_CHECKING:
    from slither.vyper_parsing.declarations.contract import ContractVyper


class StructVyper:
    def __init__(self, structure: Structure, struct: StructDef, module: ContractVyper) -> None:
        self._structure = structure
        self._module = module
        structure.name = struct.name
        structure.canonical_name = f"{module.underlying_contract.name}.{struct.name}"
        self._fields = [x for x in struct.body if isinstance(x, AnnAssign)]

    def analyze(self) -> None:
        compilation_unit = self._module.underlying_contract.compilation_unit
        for field in self._fields:
            elem = StructureVariable()
            elem.set_structure(self._structure)
            elem.set_offset(field.src, compilation_unit)
            name = field.target.id
            elem.name = name
            elem.type = parse_annotation(field.annotation, self._module)
            self._structure.elems[name] = elem
            self._structure.add_elem_in_order(name)
        self._fields = []
