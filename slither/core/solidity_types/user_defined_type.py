from typing import TYPE_CHECKING, Any, overload
import math

from slither.core.solidity_types.type import Type
from slither.exceptions import SlitherException

if TYPE_CHECKING:
    from slither.core.declarations.structure import Structure
    from slither.core.declarations.enum import Enum
    from slither.core.declarations.contract import Contract


def _kind_of(t: "Contract | Enum | Structure") -> "type[UserDefinedType]":
    from slither.core.declarations.structure import Structure
    from slither.core.declarations.enum import Enum
    from slither.core.declarations.contract import Contract

    if isinstance(t, Contract):
        return ContractType
    if isinstance(t, Structure):
        return StructureType
    if isinstance(t, Enum):
        return EnumType
    raise SlitherException(f"{t} ({type(t).__name__}) is not a contract, structure or enum")


class UserDefinedType(Type):
    """The type of a contract, a structure or an enum.

    UserDefinedType(t) builds the subclass of t's kind: ContractType, StructureType or EnumType,
    whose .type is the Contract, Structure or Enum.
    """

    @overload
    def __new__(cls, t: "Contract") -> "ContractType": ...
    @overload
    def __new__(cls, t: "Structure") -> "StructureType": ...
    @overload
    def __new__(cls, t: "Enum") -> "EnumType": ...
    @overload
    def __new__(cls, t: "Contract | Enum | Structure") -> "UserDefinedType": ...
    def __new__(cls, t: "Contract | Enum | Structure") -> "UserDefinedType":
        kind = _kind_of(t)
        if cls is not UserDefinedType and cls is not kind:
            raise SlitherException(f"{cls.__name__} cannot hold {t} ({type(t).__name__})")
        return super().__new__(kind)

    def __init__(self, t: "Contract | Enum | Structure") -> None:
        super().__init__()
        self._type = t

    def __getnewargs__(self) -> tuple["Contract | Enum | Structure"]:
        # copy and pickle create the object with __new__(cls, *these)
        return (self._type,)

    @property
    def is_dynamic(self) -> bool:
        return False

    @property
    def type(self) -> "Contract | Enum | Structure":
        return self._type

    @property
    def storage_size(self) -> tuple[int, bool]:
        raise SlitherException(f"{self} does not have storage size")

    def __str__(self) -> str:
        from slither.core.declarations.structure_contract import StructureContract
        from slither.core.declarations.enum_contract import EnumContract

        type_used = self.type
        if isinstance(type_used, (EnumContract, StructureContract)):
            return str(type_used.contract) + "." + str(type_used.name)
        return str(type_used.name)

    def __eq__(self, other: Any) -> bool:
        from slither.core.declarations.contract import Contract

        if not isinstance(other, UserDefinedType):
            return False
        if isinstance(self.type, Contract) and isinstance(other.type, Contract):
            return self.type == other.type.name
        return self.type == other.type

    def __hash__(self) -> int:
        return hash(str(self))


class ContractType(UserDefinedType):
    """The type of a contract, an interface or a library: an address in storage"""

    _type: "Contract"

    def __init__(self, t: "Contract") -> None:
        super().__init__(t)

    @property
    def type(self) -> "Contract":
        return self._type

    @property
    def storage_size(self) -> tuple[int, bool]:
        return 20, False


class StructureType(UserDefinedType):
    _type: "Structure"

    def __init__(self, t: "Structure") -> None:
        super().__init__(t)

    @property
    def type(self) -> "Structure":
        return self._type

    @property
    def storage_size(self) -> tuple[int, bool]:
        # todo there's some duplicate logic here and slither_core, can we refactor this?
        slot = 0
        offset = 0
        for elem in self._type.elems_ordered:
            elem_type = elem.type
            assert isinstance(elem_type, Type)
            size, new_slot = elem_type.storage_size
            if new_slot:
                if offset > 0:
                    slot += 1
                    offset = 0
            elif size + offset > 32:
                slot += 1
                offset = 0

            if new_slot:
                slot += math.ceil(size / 32)
            else:
                offset += size
        if offset > 0:
            slot += 1
        return slot * 32, True


class EnumType(UserDefinedType):
    _type: "Enum"

    def __init__(self, t: "Enum") -> None:
        super().__init__(t)

    @property
    def type(self) -> "Enum":
        return self._type

    @property
    def storage_size(self) -> tuple[int, bool]:
        # Enums have at most 256 members and are stored as uint8
        return 1, False
