from __future__ import annotations

from typing import TYPE_CHECKING

from slither.core.declarations.event_contract import EventContract
from slither.core.variables.event_variable import EventVariable
from slither.vyper_parsing.ast.types import AnnAssign, Call, EventDef, Name
from slither.vyper_parsing.type_parsing import parse_annotation

if TYPE_CHECKING:
    from slither.vyper_parsing.declarations.contract import ContractVyper


def _is_indexed(annotation: object) -> bool:
    return (
        isinstance(annotation, Call)
        and isinstance(annotation.func, Name)
        and annotation.func.id == "indexed"
    )


class EventVyper:
    def __init__(self, event: EventContract, event_def: EventDef, module: ContractVyper) -> None:
        self._event = event
        self._event.name = event_def.name
        self._fields = [x for x in event_def.body if isinstance(x, AnnAssign)]
        self._module = module

    @property
    def underlying_event(self) -> EventContract:
        return self._event

    def analyze(self) -> None:
        compilation_unit = self._module.underlying_contract.compilation_unit
        for field in self._fields:
            elem = EventVariable()
            elem.set_offset(field.src, compilation_unit)
            elem.name = field.target.id
            elem.indexed = _is_indexed(field.annotation)
            elem.type = parse_annotation(field.annotation, self._module)
            self._event.elems.append(elem)
        self._fields = []
