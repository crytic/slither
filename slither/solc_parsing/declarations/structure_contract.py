"""
Structure module
"""

from typing import Any, TYPE_CHECKING

from slither.core.declarations.structure_contract import StructureContract
from slither.core.variables.structure_variable import StructureVariable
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
        st: StructureContract,
        struct: dict[str, Any],
        contract_parser: "ContractSolc",
    ) -> None:
        if contract_parser.is_compact_ast:
            name = struct["name"]
            attributes = struct
        else:
            name = struct["attributes"][contract_parser.get_key()]
            attributes = struct["attributes"]
        if "canonicalName" in attributes:
            canonicalName = attributes["canonicalName"]
        else:
            canonicalName = contract_parser.underlying_contract.name + "." + name

        children = struct["members"] if "members" in struct else struct.get("children", [])

        self._structure = st
        st.name = name
        st.canonical_name = canonicalName
        self._contract_parser = contract_parser

        self._elemsNotParsed = children

    def analyze(self) -> None:
        for elem_to_parse in self._elemsNotParsed:
            elem = StructureVariable()
            elem.set_structure(self._structure)
            elem.set_offset(elem_to_parse["src"], self._structure.contract.compilation_unit)

            elem_parser = StructureVariableSolc(elem, elem_to_parse)
            elem_parser.analyze(self._contract_parser)

            elem_name = elem.name
            if elem_name is None:
                raise ParsingError(f"Structure member without a name in {self._structure.name}")
            self._structure.elems[elem_name] = elem
            self._structure.add_elem_in_order(elem_name)
        self._elemsNotParsed = []
