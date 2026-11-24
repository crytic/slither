"""
Structure module
"""

from typing import TYPE_CHECKING

from slither.core.declarations.structure import Structure
from slither.core.variables.structure_variable import StructureVariable
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.exceptions import ParsingError
from slither.solc_parsing.variables.structure_variable import StructureVariableSolc

if TYPE_CHECKING:
    from slither.solc_parsing.declarations.contract import ContractSolc


class StructureContractSolc:
    """
    Structure class
    """

    # elems = [(type, name)]

    def __init__(
        self,
        st: Structure,
        struct: n.StructDefinition,
        contract_parser: "ContractSolc",
    ) -> None:
        self._structure = st
        st.name = struct.name
        st.canonical_name = (
            struct.canonical_name or contract_parser.underlying_contract.name + "." + struct.name
        )

        self._contract_parser = contract_parser
        self._elemsNotParsed = struct.members

    def analyze(self) -> None:
        for elem_to_parse in self._elemsNotParsed:
            elem = StructureVariable()
            elem.set_structure(self._structure)
            elem.set_offset(elem_to_parse.src, self._contract_parser.compilation_unit)

            elem_parser = StructureVariableSolc(elem, elem_to_parse)
            elem_parser.analyze(self._contract_parser)

            elem_name = elem.name
            if elem_name is None:
                raise ParsingError(f"Structure member without a name in {self._structure.name}")
            self._structure.elems[elem_name] = elem
            self._structure.add_elem_in_order(elem_name)
        self._elemsNotParsed = []
