from typing import TYPE_CHECKING
from slither.core.variables.variable import Variable


if TYPE_CHECKING:
    from slither.core.declarations import Structure


class StructureVariable(Variable):
    __slots__ = ("_structure",)

    def __init__(self) -> None:
        super().__init__()
        self._structure: Structure | None = None

    def set_structure(self, structure: "Structure") -> None:
        self._structure = structure

    @property
    def structure(self) -> "Structure":
        assert self._structure is not None, "Structure of the variable accessed before being set"
        return self._structure
