"""
Structure module
"""

from typing import TYPE_CHECKING

from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations.structure_top_level import StructureTopLevel
from slither.core.variables.structure_variable import StructureVariable
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.exceptions import ParsingError
from slither.solc_parsing.declarations.caller_context import CallerContextExpression
from slither.solc_parsing.variables.structure_variable import StructureVariableSolc

if TYPE_CHECKING:
    from slither.solc_parsing.slither_compilation_unit_solc import SlitherCompilationUnitSolc


class StructureTopLevelSolc(CallerContextExpression):
    """
    Structure class
    """

    # elems = [(type, name)]

    def __init__(
        self,
        st: StructureTopLevel,
        struct: n.StructDefinition,
        slither_parser: "SlitherCompilationUnitSolc",
    ) -> None:
        self._structure = st
        st.name = struct.name
        st.canonical_name = struct.canonical_name or struct.name

        self._slither_parser = slither_parser
        self._elemsNotParsed = struct.members

    def analyze(self) -> None:
        for elem_to_parse in self._elemsNotParsed:
            elem = StructureVariable()
            elem.set_structure(self._structure)
            elem.set_offset(elem_to_parse.src, self._slither_parser.compilation_unit)

            elem_parser = StructureVariableSolc(elem, elem_to_parse)
            elem_parser.analyze(self)

            elem_name = elem.name
            if elem_name is None:
                raise ParsingError(f"Structure member without a name in {self._structure.name}")
            self._structure.elems[elem_name] = elem
            self._structure.add_elem_in_order(elem_name)
        self._elemsNotParsed = []

    @property
    def compilation_unit(self) -> SlitherCompilationUnit:
        return self._slither_parser.compilation_unit

    @property
    def slither_parser(self) -> "SlitherCompilationUnitSolc":
        return self._slither_parser

    @property
    def underlying_structure(self) -> StructureTopLevel:
        return self._structure
