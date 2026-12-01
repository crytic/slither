"""Runtime values of the SlithIR interpreter.

Value types are plain Python objects: integers, enums, addresses and contracts are `int`,
`bool` is `bool` and `bytesN` is `bytes` of length N.  Reference types in memory are mutable
objects shared by reference, as memory pointers are in the EVM.  Storage references are
`StorageRef` slot pointers into the account's storage words.
"""

from collections.abc import MutableMapping, MutableSequence
from dataclasses import dataclass
from typing import final

from slither.core.declarations.function import Function
from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.function_type import FunctionType
from slither.core.solidity_types.mapping_type import MappingType
from slither.core.solidity_types.type import Type
from slither.slithir.interpreter.errors import Unsupported
from slither.slithir.interpreter.types import (
    bytes_n,
    fixed_length,
    int_info,
    is_address,
    is_bool,
    is_dynamic_bytes,
    is_string,
    struct_members,
    struct_of,
    unalias,
)


class BytesValue:
    """`bytes` or `string` in memory."""

    __slots__ = ("data", "is_string", "zero_slot")

    def __init__(self, data: bytes | bytearray, is_string: bool = False) -> None:
        self.data = bytearray(data)
        self.is_string = is_string
        # A zero value, which solc points to the zero slot of memory (0x60) instead of allocating
        self.zero_slot = False


class ArrayValue:
    """Fixed or dynamic array in memory, or in calldata (whose items are decoded when read, see
    interpreter.calldata)."""

    __slots__ = ("elem_type", "items", "zero_slot")

    def __init__(self, elem_type: Type, items: MutableSequence["Value"]) -> None:
        self.elem_type = elem_type
        self.items = items
        # A zero dynamic array, which solc points to the zero slot of memory (0x60)
        self.zero_slot = False


class StructValue:
    """Struct in memory, or in calldata (see interpreter.calldata): member name -> value."""

    __slots__ = ("fields", "struct_type")

    def __init__(self, struct_type: Type, fields: MutableMapping[str, "Value"]) -> None:
        self.struct_type = struct_type
        self.fields = fields


@final
@dataclass(frozen=True)
class StorageRef:
    """Pointer to a storage location holding a value of `type`."""

    type: Type
    slot: int
    offset: int = 0
    # In the transient storage (EIP-1153) instead of the storage
    transient: bool = False

    def at(self, t: Type, slot: int, offset: int = 0) -> "StorageRef":
        """A location in the same storage space; slots wrap at 2**256, as in the EVM."""
        return StorageRef(t, slot % 2**256, offset, self.transient)


@final
@dataclass(frozen=True)
class FunctionValue:
    """Function pointer.

    An internal pointer holds its `function` (None when zero-initialised). An external pointer
    is an `address` and a `selector`, like in the EVM, and has no `function`.
    """

    function: Function | None
    address: int | None = None
    selector: bytes | None = None

    @property
    def is_external(self) -> bool:
        return self.address is not None


type Value = (
    int
    | bool
    | bytes
    | BytesValue
    | ArrayValue
    | StructValue
    | StorageRef
    | FunctionValue
    | tuple["Value", ...]
)


def default_value(t: Type) -> Value:
    """The zero value of a type in memory."""
    t = unalias(t)
    scalar = _default_scalar(t)
    if scalar is not None:
        return scalar
    if is_dynamic_bytes(t):
        zero = BytesValue(b"", is_string(t))
        zero.zero_slot = True
        return zero
    if isinstance(t, ArrayType):
        length = fixed_length(t)
        items = [default_value(t.type) for _ in range(length or 0)]
        array = ArrayValue(t.type, items)
        array.zero_slot = length is None
        return array
    struct = struct_of(t)
    if struct is None:
        raise Unsupported(f"no default value for type {t}")
    fields: dict[str, Value] = {}
    for name, member_type in struct_members(struct):
        if not isinstance(member_type, MappingType):
            fields[name] = default_value(member_type)
    return StructValue(t, fields)


def _default_scalar(t: Type) -> Value | None:
    """The zero value of a value type, None for other types."""
    if int_info(t) is not None or is_address(t):
        return 0
    if is_bool(t):
        return False
    size = bytes_n(t)
    if size is not None:
        return bytes(size)
    if not isinstance(t, FunctionType):
        return None
    return FunctionValue(None, 0, bytes(4)) if t.is_external else FunctionValue(None)


def copy_memory(value: Value) -> Value:
    """Deep copy of a memory value (used when crossing an ABI boundary)."""
    if isinstance(value, BytesValue):
        return BytesValue(value.data, value.is_string)
    if isinstance(value, ArrayValue):
        return ArrayValue(value.elem_type, [copy_memory(item) for item in value.items])
    if isinstance(value, StructValue):
        fields = {name: copy_memory(item) for name, item in value.fields.items()}
        return StructValue(value.struct_type, fields)
    if isinstance(value, tuple):
        return tuple(copy_memory(item) for item in value)
    return value


def bytes_of(value: Value) -> bytes:
    """The bytes of a `bytes`, `string` or `bytesN` value."""
    if isinstance(value, BytesValue):
        return bytes(value.data)
    if isinstance(value, bytes):
        return value
    raise Unsupported(f"expected bytes, got {value!r}")
