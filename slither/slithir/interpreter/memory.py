"""The byte-level memory of a message call, as inline assembly sees it.

Solidity code works on memory values as Python objects (`BytesValue`, `ArrayValue`,
`StructValue`). Inline assembly sees memory as bytes, and a memory variable as a pointer. The two
views are kept coherent at the boundaries of assembly blocks:

- an object gets an address the first time assembly can see it (a block starts while a variable
  holds it, or assembly reads a pointer to it): it is laid out like solc does (a length word
  before the items of `bytes` and dynamic arrays, one word per item or member, nested reference
  values as pointers) at the free memory pointer, which moves past it;
- when a block starts, the objects that Solidity code changed since the last block are written
  again (`flush`); when it ends, every placed object is read back in place (`load`), so the
  variables sharing it see what assembly wrote, and a pointer assembly assigned to a memory
  variable becomes the object at that address (`object_at`).

The free memory pointer (at 0x40) starts at 0x80, like solc sets it, but Solidity allocations
only move it when assembly sees the allocated object: the absolute addresses (and msize) differ
from the EVM's. Two objects of different types at the same address (a pointer cast in assembly)
are only coherent at block boundaries.
"""

from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.function_type import FunctionType
from slither.core.solidity_types.mapping_type import MappingType
from slither.core.solidity_types.type import Type
from slither.slithir.interpreter.errors import Unsupported
from slither.slithir.interpreter.types import (
    bytes_n,
    enum_of,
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
from slither.slithir.interpreter.values import (
    ArrayValue,
    BytesValue,
    FunctionValue,
    StructValue,
    Value,
)

WORD = 1 << 256
WORD_MASK = WORD - 1
FREE_POINTER = 0x40
ZERO_SLOT = 0x60
FREE_MEMORY_START = 0x80
# solc panics with 0x41 when an allocation moves the free memory pointer past this
MEMORY_POINTER_LIMIT = (1 << 64) - 1
# Memory beyond this costs more gas than a transaction can have: the interpreter does not model it
MEMORY_LIMIT = 1 << 24

MemoryObject = BytesValue | ArrayValue | StructValue


def word_of(value: Value) -> int:
    """The stack word of a value type (cleaned, as solc keeps values on the stack)."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value & WORD_MASK
    if isinstance(value, bytes) and len(value) <= 32:
        return int.from_bytes(value.ljust(32, b"\0"), "big")
    if isinstance(value, FunctionValue) and value.is_external:
        data = (value.address or 0).to_bytes(20, "big") + (value.selector or bytes(4))
        return int.from_bytes(data.ljust(32, b"\0"), "big")
    raise Unsupported(f"no word for {value!r} in assembly")


def value_of(word: int, t: Type) -> Value:
    """The value of type `t` that a word holds (higher order bits cleaned)."""
    t = unalias(t)
    info = int_info(t)
    if info is not None:
        bits, signed = info
        value = word & ((1 << bits) - 1)
        return value - (1 << bits) if signed and value >> (bits - 1) else value
    if is_bool(t):
        return word != 0
    if is_address(t):
        return word & ((1 << 160) - 1)
    size = bytes_n(t)
    if size is not None:
        return (word & WORD_MASK).to_bytes(32, "big")[:size]
    if isinstance(t, FunctionType) and t.is_external:
        data = (word & WORD_MASK).to_bytes(32, "big")
        return FunctionValue(None, int.from_bytes(data[:20], "big"), data[20:24])
    raise Unsupported(f"no value of type {t} for a word in assembly")


def clean_value_of(word: int, t: Type) -> Value:
    """The value of type `t` that a word holds; a word with dirty bits (or an enum out of range)
    is not modelled: solc cleans it, checks it or keeps it dirty depending on where it is used."""
    value = value_of(word, t)
    enum = enum_of(t)
    out_of_range = enum is not None and isinstance(value, int) and value >= len(enum.values)
    if word_of(value) != word & WORD_MASK or out_of_range:
        raise Unsupported(f"dirty value {word:#x} for {t} from assembly")
    return value


def is_memory_object(value: Value) -> bool:
    return isinstance(value, BytesValue | ArrayValue | StructValue)


def _members(t: Type) -> list[tuple[str, Type]]:
    struct = struct_of(unalias(t))
    if struct is None:
        raise Unsupported(f"not a memory struct: {t}")
    return [(n, m) for n, m in struct_members(struct) if not isinstance(m, MappingType)]


class Memory:
    """Bytes of the memory of a message call, and the objects placed in it."""

    def __init__(self) -> None:
        self.data = bytearray(FREE_MEMORY_START)
        self.store_word(FREE_POINTER, FREE_MEMORY_START)
        # id(object) -> (address, object, type), in placement order
        self.placed: dict[int, tuple[int, MemoryObject, Type]] = {}
        # (address, type) -> object, to resolve pointers
        self.at: dict[tuple[int, str], MemoryObject] = {}
        # id(object) -> its bytes when last synchronized
        self.synced: dict[int, bytes] = {}
        # The objects that assembly assigned to variables, not read yet
        self.unread: set[int] = set()

    # Bytes ---------------------------------------------------------------------------------

    def _extend(self, end: int) -> None:
        if end > MEMORY_LIMIT:
            raise Unsupported(f"memory access up to {end:#x} (out of gas)")
        if end > len(self.data):
            self.data.extend(bytes((end + 31) // 32 * 32 - len(self.data)))

    def read(self, start: int, size: int) -> bytes:
        if size == 0:
            return b""
        self._extend(start + size)
        return bytes(self.data[start : start + size])

    def write(self, start: int, data: bytes) -> None:
        if not data:
            return
        self._extend(start + len(data))
        self.data[start : start + len(data)] = data

    def load_word(self, start: int) -> int:
        return int.from_bytes(self.read(start, 32), "big")

    def store_word(self, start: int, word: int) -> None:
        self.write(start, (word & WORD_MASK).to_bytes(32, "big"))

    def allocate(self, size: int) -> int:
        address = self.load_word(FREE_POINTER)
        self.store_word(FREE_POINTER, address + (size + 31) // 32 * 32)
        return address

    # Objects -------------------------------------------------------------------------------

    def address_of(self, obj: MemoryObject, t: Type) -> int:
        """The address of `obj`, placed at the free memory pointer if it has none."""
        placed = self.placed.get(id(obj))
        if placed is not None:
            return placed[0]
        if _at_zero_slot(obj):
            self._register(ZERO_SLOT, obj, t)
            self.synced[id(obj)] = self._encode(obj, t)
            return ZERO_SLOT
        address = self.allocate(_size(obj, t))
        self._register(address, obj, t)
        self._serialize(address, obj, t)
        return address

    def _register(self, address: int, obj: MemoryObject, t: Type) -> None:
        self.placed[id(obj)] = (address, obj, t)
        if address != ZERO_SLOT:
            self.at[(address, str(t))] = obj

    def _serialize(self, address: int, obj: MemoryObject, t: Type) -> None:
        data = self._encode(obj, t)
        self.write(address, data)
        self.synced[id(obj)] = data

    def _encode(self, obj: MemoryObject, t: Type) -> bytes:
        if isinstance(obj, BytesValue):
            size = (len(obj.data) + 31) // 32 * 32
            return len(obj.data).to_bytes(32, "big") + bytes(obj.data).ljust(size, b"\0")
        if isinstance(obj, ArrayValue):
            array = unalias(t)
            assert isinstance(array, ArrayType)
            items = b"".join(self._item_word(item, array.type) for item in obj.items)
            if fixed_length(array) is not None:
                return items
            return len(obj.items).to_bytes(32, "big") + items
        members = _members(t)
        return b"".join(self._item_word(obj.fields[name], m) for name, m in members)

    def _item_word(self, item: Value, t: Type) -> bytes:
        if is_memory_object(item):
            assert isinstance(item, BytesValue | ArrayValue | StructValue)
            return self.address_of(item, t).to_bytes(32, "big")
        return word_of(item).to_bytes(32, "big")

    def flush(self) -> None:
        """Write the placed objects that Solidity code changed since they were synchronized."""
        for address, obj, t in list(self.placed.values()):
            if id(obj) in self.unread:
                continue
            data = self._encode(obj, t)
            if data != self.synced.get(id(obj)):
                self.write(address, data)
                self.synced[id(obj)] = data

    def load(self) -> None:
        """Read every placed object back from the bytes, in place."""
        for address, obj, t in list(self.placed.values()):
            self._decode_into(address, obj, t)

    def object_at(self, address: int, t: Type, read: bool = True) -> MemoryObject:
        """The object of type `t` at `address`: the one placed there, or one read from the bytes.

        Without `read`, a new object is only read when the block ends (assembly assigns a
        pointer to a variable before it writes the object).
        """
        obj = self.at.get((address, str(t)))
        if obj is not None:
            return obj
        obj = _empty(t)
        self._register(address, obj, t)
        if read:
            self._decode_into(address, obj, t)
        else:
            self.unread.add(id(obj))
        return obj

    def _decode_into(self, address: int, obj: MemoryObject, t: Type) -> None:
        if isinstance(obj, BytesValue):
            length = self._length_at(address)
            obj.data[:] = self.read(address + 32, length)
        elif isinstance(obj, ArrayValue):
            array = unalias(t)
            assert isinstance(array, ArrayType)
            length = fixed_length(array)
            start = address
            if length is None:
                length = self._length_at(address)
                start += 32
            obj.items[:] = [self._item(start + 32 * i, array.type) for i in range(length)]
        else:
            for index, (name, member) in enumerate(_members(t)):
                obj.fields[name] = self._item(address + 32 * index, member)
        self.unread.discard(id(obj))
        self.synced[id(obj)] = self._encode(obj, t)

    def _length_at(self, address: int) -> int:
        length = self.load_word(address)
        if address + 32 + length > MEMORY_LIMIT:
            raise Unsupported(f"memory object of length {length} at {address:#x}")
        return length

    def _item(self, address: int, t: Type) -> Value:
        word = self.load_word(address)
        t = unalias(t)
        if is_dynamic_bytes(t) or isinstance(t, ArrayType) or struct_of(t) is not None:
            return self.object_at(word, t)
        return clean_value_of(word, t)


def _at_zero_slot(obj: MemoryObject) -> bool:
    if isinstance(obj, BytesValue):
        return obj.zero_slot and not obj.data
    return isinstance(obj, ArrayValue) and obj.zero_slot and not obj.items


def _size(obj: MemoryObject, t: Type) -> int:
    if isinstance(obj, BytesValue):
        return 32 + (len(obj.data) + 31) // 32 * 32
    if isinstance(obj, ArrayValue):
        array = unalias(t)
        fixed = isinstance(array, ArrayType) and fixed_length(array) is not None
        return 32 * len(obj.items) + (0 if fixed else 32)
    return 32 * len(_members(t))


def _empty(t: Type) -> MemoryObject:
    t = unalias(t)
    if is_dynamic_bytes(t):
        return BytesValue(b"", is_string(t))
    if isinstance(t, ArrayType):
        return ArrayValue(t.type, [])
    if struct_of(t) is not None:
        return StructValue(t, {})
    raise Unsupported(f"no memory object of type {t}")
