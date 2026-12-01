"""
EventContract module
"""

from typing import TYPE_CHECKING

from slither.core.declarations.natspec import parse_natspec
from slither.core.declarations.event_contract import EventContract
from slither.core.variables.event_variable import EventVariable
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.variables.event_variable import EventVariableSolc

if TYPE_CHECKING:
    from slither.solc_parsing.declarations.contract import ContractSolc


class EventContractSolc:
    """
    EventContract class
    """

    def __init__(
        self, event: EventContract, event_data: n.EventDefinition, contract_parser: "ContractSolc"
    ) -> None:
        self._event = event
        self._contract_parser = contract_parser

        self._event.name = event_data.name
        self._event.anonymous = event_data.anonymous
        self._event.natspec = parse_natspec(event_data.documentation)
        self._elemsNotParsed = event_data.parameters.parameters

    def analyze(self) -> None:
        for elem_to_parse in self._elemsNotParsed:
            elem = EventVariable()
            elem.set_offset(elem_to_parse.src, self._contract_parser.compilation_unit)
            elem_parser = EventVariableSolc(elem, elem_to_parse)
            elem_parser.analyze(self._contract_parser)

            self._event.elems.append(elem)

        self._elemsNotParsed = []
