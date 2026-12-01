from typing import TYPE_CHECKING

from slither.core.source_mapping.source_mapping import SourceMapping

if TYPE_CHECKING:
    from slither.core.variables.structure_variable import StructureVariable
    from slither.core.compilation_unit import SlitherCompilationUnit


class Structure(SourceMapping):
    def __init__(self, compilation_unit: "SlitherCompilationUnit") -> None:
        super().__init__()
        self._name: str | None = None
        self._canonical_name: str | None = None
        self._elems: dict[str, StructureVariable] = {}
        # Name of the elements in the order of declaration
        self._elems_ordered: list[str] = []
        self.compilation_unit = compilation_unit

    @property
    def canonical_name(self) -> str:
        assert self._canonical_name is not None and self._canonical_name != ""
        return self._canonical_name

    @canonical_name.setter
    def canonical_name(self, name: str) -> None:
        self._canonical_name = name

    @property
    def name(self) -> str:
        assert self._name is not None and self._name != ""
        return self._name

    @name.setter
    def name(self, new_name: str) -> None:
        self._name = new_name

    @property
    def elems(self) -> dict[str, "StructureVariable"]:
        return self._elems

    def add_elem_in_order(self, s: str) -> None:
        self._elems_ordered.append(s)

    @property
    def elems_ordered(self) -> list["StructureVariable"]:
        ret = []
        for e in self._elems_ordered:
            ret.append(self._elems[e])
        return ret

    def __str__(self) -> str:
        return self.name

    def __eq__(self, other) -> bool:
        if not isinstance(other, Structure):
            return False
        if len(self.elems) != len(other.elems):
            return False
        for idx, elem in enumerate(self.elems_ordered):
            other_elem = other.elems_ordered[idx]
            if str(other_elem.type) != str(elem.type) or other_elem.name != elem.name:
                return False
        return self.name == other.name

    def __hash__(self):
        return hash(self.name)
