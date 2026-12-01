from typing import TYPE_CHECKING

from slither.core.string_enum import member_of
from slither.core.variables.data_location import DataLocation
from slither.core.variables.variable import Variable
from slither.core.solidity_types.user_defined_type import StructureType
from slither.core.solidity_types.mapping_type import MappingType
from slither.core.solidity_types.elementary_type import ElementaryType


if TYPE_CHECKING:
    from slither.core.declarations import Function


class LocalVariable(Variable):
    __slots__ = ("_function", "_location")

    def __init__(self) -> None:
        super().__init__()
        self._location: DataLocation | None = None
        self._function: Function | None = None

    def set_function(self, function: "Function") -> None:
        self._function = function

    @property
    def function(self) -> "Function":
        assert self._function
        return self._function

    def set_location(self, loc: DataLocation | str) -> None:
        """A string location is deprecated: pass a DataLocation"""
        self._location = member_of(DataLocation, loc)

    @property
    def location(self) -> DataLocation | None:
        """The data location written in the declaration, or DataLocation.DEFAULT"""
        return self._location

    @property
    def is_scalar(self) -> bool:
        return isinstance(self.type, ElementaryType) and not self.is_storage

    @property
    def non_ssa_version(self) -> "LocalVariable":
        return self

    @property
    def is_storage_pointer(self) -> bool:
        return self.is_storage

    @property
    def is_storage(self) -> bool:
        """
            Return true if the variable is located in storage
            See https://solidity.readthedocs.io/en/v0.4.24/types.html?highlight=storage%20location#data-location
        Returns:
            (bool)
        """

        from slither.core.solidity_types.array_type import ArrayType

        location = self._location
        if location in (DataLocation.MEMORY, DataLocation.CALLDATA):
            return False
        # Use by slithIR SSA
        if location is DataLocation.REFERENCE_TO_STORAGE:
            return False
        if location is DataLocation.STORAGE:
            return True

        if isinstance(self.type, (ArrayType, MappingType)):
            return True

        return isinstance(self.type, StructureType)

    @property
    def canonical_name(self) -> str:
        return f"{self.function.canonical_name}.{self.name}"
