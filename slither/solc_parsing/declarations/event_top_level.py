"""
EventTopLevel module
"""

from typing import TYPE_CHECKING

from slither.core.declarations.natspec import parse_natspec
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations.event_top_level import EventTopLevel
from slither.core.variables.event_variable import EventVariable
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.declarations.caller_context import CallerContextExpression
from slither.solc_parsing.variables.event_variable import EventVariableSolc

if TYPE_CHECKING:
    from slither.solc_parsing.slither_compilation_unit_solc import SolidityCompilationUnit


class EventTopLevelSolc(CallerContextExpression):
    """
    EventTopLevel class
    """

    def __init__(
        self,
        event: EventTopLevel,
        event_data: n.EventDefinition,
        slither_parser: "SolidityCompilationUnit",
    ) -> None:
        self._event = event
        self._slither_parser = slither_parser

        self._event.name = event_data.name
        self._event.anonymous = event_data.anonymous
        self._event.natspec = parse_natspec(event_data.documentation)
        self._elemsNotParsed = event_data.parameters.parameters

    def analyze(self) -> None:
        for elem_to_parse in self._elemsNotParsed:
            elem = EventVariable()
            elem.set_offset(elem_to_parse.src, self._slither_parser.compilation_unit)
            elem_parser = EventVariableSolc(elem, elem_to_parse)
            elem_parser.analyze(self)
            self._event.elems.append(elem)

        self._elemsNotParsed = []

    @property
    def compilation_unit(self) -> SlitherCompilationUnit:
        return self._slither_parser.compilation_unit

    @property
    def slither_parser(self) -> "SolidityCompilationUnit":
        return self._slither_parser

    @property
    def underlying_event(self) -> EventTopLevel:
        return self._event
