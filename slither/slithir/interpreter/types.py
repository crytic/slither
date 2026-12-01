"""Helpers that classify Slither types the way the EVM lays them out."""

from slither.core.declarations.enum import Enum
from slither.core.declarations.enum_contract import EnumContract
from slither.core.declarations.structure import Structure
from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.solidity_types.function_ref_type import FunctionRefType
from slither.core.solidity_types.function_type import FunctionType
from slither.core.solidity_types.mapping_type import MappingType
from slither.core.solidity_types.type import Type
from slither.core.solidity_types.tuple_type import TupleType
from slither.core.solidity_types.type_alias import TypeAlias
from slither.core.solidity_types.user_defined_type import (
    UserDefinedType,
    ContractType,
    EnumType,
    StructureType,
)
from slither.core.variables.variable import Variable
from slither.slithir.interpreter.errors import Unsupported

DECIMAL = "fixed168x10"
DECIMAL_SCALE = 10**10


def value_type(t: Type | None) -> Type | None:
    """The type of the single value a variable of type t holds: None for a tuple of values, for
    a reference to a declared function (`this.f`, whose value is a function pointer) and for no
    type."""
    if isinstance(t, TupleType | FunctionRefType):
        return None
    return t


def type_of(var: Variable) -> Type:
    """The declared type of a variable; fails clearly when Slither could not type it."""
    t = value_type(var.type)
    if t is None:
        raise Unsupported(f"variable {var.name} has no single Solidity type ({var.type!r})")
    return t


def name_of(var: Variable) -> str:
    if var.name is None:
        raise Unsupported("unnamed variable")
    return var.name


def struct_members(struct: Structure) -> list[tuple[str, Type]]:
    """(name, type) of each member, in declaration order."""
    return [(name_of(member), type_of(member)) for member in struct.elems_ordered]


def unalias(t: Type) -> Type:
    """Strip user-defined value types down to their underlying elementary type."""
    while isinstance(t, TypeAlias):
        t = t.type
    return t


def is_flag(t: Type) -> bool:
    """Vyper flags: enums whose values are bit masks (member i is 2**i), stored as uint256."""
    t = unalias(t)
    if not isinstance(t, UserDefinedType) or not isinstance(t.type, EnumContract):
        return False
    return t.type.contract.compilation_unit.is_vyper


def flag_limit(t: Type) -> int:
    """One past the largest value of a flag type (every member set)."""
    enum = enum_of(t)
    if enum is None:
        raise Unsupported(f"not a flag: {t}")
    return 1 << len(enum.values)


def is_decimal(t: Type) -> bool:
    """Vyper's decimal: a signed fixed point number with 10 decimals, in 168 bits."""
    t = unalias(t)
    return isinstance(t, ElementaryType) and t.name == DECIMAL


def int_info(t: Type) -> tuple[int, bool] | None:
    """Return (bits, signed) for integer-like types (ints, enums, flags, decimals), else None.

    A decimal is represented by its integer value scaled by 10**10.
    """
    t = unalias(t)
    if isinstance(t, ElementaryType):
        name = t.name
        if name.startswith("uint"):
            return int(name[4:] or "256"), False
        if name.startswith("int"):
            return int(name[3:] or "256"), True
        return (168, True) if name == DECIMAL else None
    if isinstance(t, EnumType):
        return (256, False) if is_flag(t) else (8, False)
    return None


def bytes_n(t: Type) -> int | None:
    """Return N for bytesN types, else None."""
    t = unalias(t)
    if isinstance(t, ElementaryType) and t.name.startswith("bytes") and t.name != "bytes":
        return int(t.name[5:])
    if isinstance(t, ElementaryType) and t.name == "byte":
        return 1
    return None


def is_address(t: Type) -> bool:
    t = unalias(t)
    if isinstance(t, ElementaryType):
        return t.name in ("address", "address payable")
    return isinstance(t, ContractType)


def is_bool(t: Type) -> bool:
    t = unalias(t)
    return isinstance(t, ElementaryType) and t.name == "bool"


def is_dynamic_bytes(t: Type) -> bool:
    """True for `bytes` and `string`."""
    t = unalias(t)
    return isinstance(t, ElementaryType) and t.name in ("bytes", "string")


def is_string(t: Type) -> bool:
    t = unalias(t)
    return isinstance(t, ElementaryType) and t.name == "string"


def struct_of(t: Type) -> Structure | None:
    if isinstance(t, StructureType):
        return t.type
    return None


def enum_of(t: Type) -> Enum | None:
    t = unalias(t)
    if isinstance(t, EnumType):
        return t.type
    return None


def is_value_type(t: Type) -> bool:
    """True when values of the type are copied, never referenced."""
    t = unalias(t)
    if isinstance(t, ElementaryType):
        return t.name not in ("bytes", "string")
    if isinstance(t, (ContractType, EnumType)):
        return True
    return isinstance(t, FunctionType)


def fixed_length(t: ArrayType) -> int | None:
    value = t.length_value
    if value is None:
        return None
    return int(str(value.value))


def value_type_size(t: Type) -> int:
    """Size in bytes of a value type in storage."""
    t = unalias(t)
    info = int_info(t)
    if info is not None:
        return info[0] // 8
    size = bytes_n(t)
    if size is not None:
        return size
    if is_address(t):
        return 20
    if is_bool(t):
        return 1
    if isinstance(t, FunctionType):
        return t.storage_size[0]
    raise Unsupported(f"no storage size for type {t}")


def storage_slots(t: Type) -> int:
    """Number of whole slots occupied by a type that starts a new slot."""
    t = unalias(t)
    if is_value_type(t):
        return 1
    if isinstance(t, ArrayType):
        length = fixed_length(t)
        if length is None:
            return 1
        return array_slots(t.type, length)
    if isinstance(t, MappingType) or is_dynamic_bytes(t):
        return 1
    struct = struct_of(t)
    if struct is not None:
        _, slots = struct_layout(struct)
        return slots
    raise Unsupported(f"no storage layout for type {t}")


def array_slots(elem: Type, length: int) -> int:
    if is_value_type(elem):
        per_slot = 32 // value_type_size(elem)
        return (length + per_slot - 1) // per_slot
    return length * storage_slots(elem)


def element_location(elem: Type, index: int) -> tuple[int, int]:
    """(slot delta, byte offset) of element `index` of an array of `elem`."""
    if is_value_type(elem):
        size = value_type_size(elem)
        per_slot = 32 // size
        return index // per_slot, (index % per_slot) * size
    return index * storage_slots(elem), 0


def struct_layout(struct: Structure) -> tuple[dict[str, tuple[int, int]], int]:
    """Member name -> (slot delta, byte offset), plus total slots used."""
    layout: dict[str, tuple[int, int]] = {}
    slot = 0
    offset = 0
    for name, member_type in struct_members(struct):
        if is_value_type(member_type):
            size = value_type_size(member_type)
            if offset + size > 32:
                slot += 1
                offset = 0
            layout[name] = (slot, offset)
            offset += size
            continue
        if offset > 0:
            slot += 1
            offset = 0
        layout[name] = (slot, 0)
        slot += storage_slots(member_type)
    if offset > 0:
        slot += 1
    return layout, max(slot, 1)


def _components(t: Type) -> list[Type]:
    """The types a value of `t` holds in storage (not through a mapping)."""
    t = unalias(t)
    if isinstance(t, ArrayType):
        return [t.type]
    struct = struct_of(t)
    if struct is None:
        return []
    return [m for _, m in struct_members(struct) if not isinstance(m, MappingType)]


def _type_key(t: Type) -> object:
    t = unalias(t)
    struct = struct_of(t)
    if struct is not None:
        return struct
    if isinstance(t, ArrayType):
        return (_type_key(t.type), fixed_length(t))
    return str(t)


def can_contain(t: Type, inner: Type) -> bool:
    """Whether a value of `t` can hold a value of `inner` (solc's canContainValueOf)."""
    wanted = _type_key(inner)
    seen: set[int] = set()
    pending = [t]
    while pending:
        current = pending.pop()
        if _type_key(current) == wanted:
            return True
        struct = struct_of(unalias(current))
        if struct is not None:
            if id(struct) in seen:
                continue
            seen.add(id(struct))
        pending.extend(_components(current))
    return False


def is_cyclic(t: Type) -> bool:
    """solc's hasCyclicDefinition: whether a value of an array or struct type can hold a value
    of the type itself (a recursive struct, or an array of one, but not a struct that merely
    has a recursive member); through mappings excluded, which storage copies do not copy."""
    return any(can_contain(component, t) for component in _components(t))
