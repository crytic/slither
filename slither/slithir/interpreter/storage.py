"""Account storage as 256-bit words, accessed through the Solidity storage layout."""

from eth_utils.crypto import keccak

from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.function_type import FunctionType
from slither.core.solidity_types.mapping_type import MappingType
from slither.core.solidity_types.type import Type
from slither.slithir.interpreter.abi import external_function_bytes, external_function_value
from slither.slithir.interpreter.conversions import coerce
from slither.slithir.interpreter.errors import Panic, PanicCodes, Unsupported
from slither.slithir.interpreter.integers import wrap
from slither.slithir.interpreter.types import (
    bytes_n,
    element_location,
    fixed_length,
    int_info,
    is_bool,
    is_dynamic_bytes,
    is_string,
    is_value_type,
    struct_layout,
    struct_members,
    struct_of,
    unalias,
    value_type_size,
)
from slither.slithir.interpreter.values import (
    ArrayValue,
    BytesValue,
    FunctionValue,
    StorageRef,
    StructValue,
    Value,
)

WORD_MASK = (1 << 256) - 1
MAX_CLEARED_ELEMENTS = 4096


def keccak_int(data: bytes) -> int:
    return int.from_bytes(keccak(data), "big")


def encode_value_word(value: Value, t: Type) -> int:
    """Encode a value type into its right-aligned storage representation."""
    t = unalias(t)
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, bytes):
        return int.from_bytes(value, "big")
    if isinstance(value, int):
        return value & ((1 << (8 * value_type_size(t))) - 1)
    if isinstance(value, FunctionValue) and value.is_external:
        return int.from_bytes(external_function_bytes(value), "big")
    # an internal function is stored as a code offset, which only the bytecode defines
    raise Unsupported(f"cannot store {value!r} as {t}")


def decode_value_word(raw: int, t: Type) -> Value:
    t = unalias(t)
    if is_bool(t):
        return raw != 0
    size = bytes_n(t)
    if size is not None:
        return raw.to_bytes(size, "big")
    info = int_info(t)
    if info is not None:
        return wrap(raw, info[0], info[1])
    if isinstance(t, FunctionType):
        if not t.is_external:
            raise Unsupported("internal function pointer read from storage")
        return external_function_value(raw.to_bytes(24, "big"))
    return raw


def mapping_key_bytes(key: Value, key_type: Type) -> bytes:
    """The bytes hashed together with the mapping slot for `key`."""
    key = coerce(key, key_type)
    if is_dynamic_bytes(key_type):
        if isinstance(key, BytesValue):
            return bytes(key.data)
        raise Unsupported(f"unexpected mapping key {key!r}")
    if isinstance(key, bytes):
        return key.ljust(32, b"\0")
    if isinstance(key, bool):
        return int(key).to_bytes(32, "big")
    if isinstance(key, int):
        return (key & WORD_MASK).to_bytes(32, "big")
    raise Unsupported(f"unexpected mapping key {key!r}")


class Storage:
    """The storage words of one account; untouched words read as zero."""

    def __init__(self) -> None:
        self.words: dict[int, int] = {}

    def load(self, slot: int) -> int:
        return self.words.get(slot & WORD_MASK, 0)

    def store(self, slot: int, word: int) -> None:
        self.words[slot & WORD_MASK] = word & WORD_MASK

    # Value types -------------------------------------------------------------------------

    def read_value(self, ref: StorageRef) -> Value:
        size = value_type_size(ref.type)
        raw = (self.load(ref.slot) >> (8 * ref.offset)) & ((1 << (8 * size)) - 1)
        return decode_value_word(raw, ref.type)

    def write_value(self, ref: StorageRef, value: Value) -> None:
        size = value_type_size(ref.type)
        mask = ((1 << (8 * size)) - 1) << (8 * ref.offset)
        raw = encode_value_word(coerce(value, ref.type), ref.type) << (8 * ref.offset)
        self.store(ref.slot, (self.load(ref.slot) & ~mask) | (raw & mask))

    # bytes and string --------------------------------------------------------------------

    def read_bytes(self, ref: StorageRef) -> bytes:
        word = self.load(ref.slot)
        if word & 1 == 0:
            length = (word & 0xFF) // 2
            return word.to_bytes(32, "big")[:length]
        length = (word - 1) // 2
        base = keccak_int(ref.slot.to_bytes(32, "big"))
        chunks = [self.load(base + i).to_bytes(32, "big") for i in range((length + 31) // 32)]
        return b"".join(chunks)[:length]

    def write_bytes(self, ref: StorageRef, data: bytes) -> None:
        word = self.load(ref.slot)
        base = keccak_int(ref.slot.to_bytes(32, "big"))
        if word & 1:
            for i in range(((word - 1) // 2 + 31) // 32):
                self.store(base + i, 0)
        if len(data) < 32:
            self.store(
                ref.slot, int.from_bytes(data.ljust(31, b"\0") + bytes([2 * len(data)]), "big")
            )
            return
        self.store(ref.slot, 2 * len(data) + 1)
        for i in range(0, len(data), 32):
            self.store(base + i // 32, int.from_bytes(data[i : i + 32].ljust(32, b"\0"), "big"))

    # Navigation --------------------------------------------------------------------------

    def length(self, ref: StorageRef) -> int:
        t = unalias(ref.type)
        if is_dynamic_bytes(t):
            return len(self.read_bytes(ref))
        if isinstance(t, ArrayType):
            fixed = fixed_length(t)
            return fixed if fixed is not None else self.load(ref.slot)
        raise Unsupported(f"no length for storage {t}")

    def element(self, ref: StorageRef, index: int) -> StorageRef:
        t = unalias(ref.type)
        if not isinstance(t, ArrayType):
            raise Unsupported(f"cannot index storage {t}")
        if index < 0 or index >= self.length(ref):
            raise Panic(PanicCodes.OUT_OF_BOUNDS)
        base = ref.slot
        if fixed_length(t) is None:
            base = keccak_int(ref.slot.to_bytes(32, "big"))
        delta, offset = element_location(t.type, index)
        return StorageRef(t.type, base + delta, offset)

    def mapping_entry(self, ref: StorageRef, key: Value) -> StorageRef:
        t = unalias(ref.type)
        if not isinstance(t, MappingType):
            raise Unsupported(f"not a mapping: {t}")
        data = mapping_key_bytes(key, t.type_from) + ref.slot.to_bytes(32, "big")
        return StorageRef(t.type_to, keccak_int(data), 0)

    def member(self, ref: StorageRef, name: str) -> StorageRef:
        struct = struct_of(unalias(ref.type))
        if struct is None:
            raise Unsupported(f"not a struct: {ref.type}")
        layout, _ = struct_layout(struct)
        delta, offset = layout[name]
        member_type = dict(struct_members(struct))[name]
        return StorageRef(member_type, ref.slot + delta, offset)

    def set_length(self, ref: StorageRef, new_length: int) -> None:
        t = unalias(ref.type)
        if is_dynamic_bytes(t):
            if new_length > MAX_CLEARED_ELEMENTS:
                raise Unsupported(f"resizing bytes to {new_length} bytes")
            data = self.read_bytes(ref)
            self.write_bytes(ref, data[:new_length].ljust(new_length, b"\0"))
            return
        if not isinstance(t, ArrayType) or fixed_length(t) is not None:
            raise Unsupported(f"cannot resize {t}")
        old_length = self.load(ref.slot)
        if old_length - new_length > MAX_CLEARED_ELEMENTS:
            self._clear_slot_range(ref, t.type, new_length, old_length)
        else:
            for index in range(new_length, old_length):
                self.clear(self.element(ref, index))
        self.store(ref.slot, new_length)

    def _clear_slot_range(self, ref: StorageRef, elem: Type, start: int, end: int) -> None:
        """Clear elements [start, end) of a huge array like solc: by slots, which wrap at 2**256
        (an empty range when the end slot wraps below the start slot)."""
        if not is_value_type(elem):
            raise Unsupported(f"shrinking an array of {end - start} {elem} elements")
        per_slot = 32 // value_type_size(elem)
        first_full = -(-start // per_slot)
        for index in range(start, min(end, first_full * per_slot)):
            self.clear(self.element(ref, index))
        base = keccak_int(ref.slot.to_bytes(32, "big"))
        first = (base + first_full) & WORD_MASK
        last = (base - (-end // per_slot)) & WORD_MASK
        for slot in [s for s in self.words if first <= s < last]:
            self.words[slot] = 0

    # Whole values ------------------------------------------------------------------------

    def load_ref(self, ref: StorageRef) -> Value:
        """Value types are read; reference types stay storage pointers."""
        if is_value_type(ref.type):
            return self.read_value(ref)
        return ref

    def to_memory(self, ref: StorageRef) -> Value:
        """Copy a storage value into a fresh memory value."""
        t = unalias(ref.type)
        if is_value_type(t):
            return self.read_value(ref)
        if is_dynamic_bytes(t):
            return BytesValue(self.read_bytes(ref), is_string(t))
        if isinstance(t, ArrayType):
            length = self.length(ref)
            if length > MAX_CLEARED_ELEMENTS:
                raise Unsupported(f"copying a storage array of {length} elements to memory")
            items = [self.to_memory(self.element(ref, i)) for i in range(length)]
            return ArrayValue(t.type, items)
        struct = struct_of(t)
        if struct is not None:
            fields: dict[str, Value] = {}
            for name, member_type in struct_members(struct):
                if not isinstance(member_type, MappingType):
                    fields[name] = self.to_memory(self.member(ref, name))
            return StructValue(t, fields)
        raise Unsupported(f"cannot copy storage {t} to memory")

    def assign(self, ref: StorageRef, value: Value, source: Type | None = None) -> None:
        """`ref = value` with Solidity copy semantics; `source` is the type of the assigned
        expression, when known (Vyper copies Bytes and String according to its bound)."""
        if isinstance(value, StorageRef):
            if value == ref:
                return
            value = self.to_memory(value)
        t = unalias(ref.type)
        if is_value_type(t):
            self.write_value(ref, value)
        elif is_dynamic_bytes(t):
            self.write_bytes(ref, _bytes_of(value))
        elif isinstance(t, ArrayType):
            self._assign_array(ref, t, value)
        elif struct_of(t) is not None:
            self._assign_struct(ref, value)
        else:
            raise Unsupported(f"cannot assign to storage {t}")

    def _assign_array(self, ref: StorageRef, t: ArrayType, value: Value) -> None:
        if not isinstance(value, ArrayValue):
            raise Unsupported(f"cannot assign {value!r} to {t}")
        if fixed_length(t) is None:
            self.set_length(ref, len(value.items))
        for index, item in enumerate(value.items):
            self.assign(self.element(ref, index), item)
        for index in range(len(value.items), self.length(ref)):
            self.clear(self.element(ref, index))

    def _assign_struct(self, ref: StorageRef, value: Value) -> None:
        if not isinstance(value, StructValue):
            raise Unsupported(f"cannot assign {value!r} to struct {ref.type}")
        for name, item in value.fields.items():
            self.assign(self.member(ref, name), item)

    def clear(self, ref: StorageRef) -> None:
        """`delete ref`: reset to the zero value (mappings are left untouched)."""
        t = unalias(ref.type)
        if is_value_type(t):
            self.write_value(ref, 0 if bytes_n(t) is None else bytes(bytes_n(t) or 0))
        elif is_dynamic_bytes(t):
            self.write_bytes(ref, b"")
        elif isinstance(t, ArrayType):
            if fixed_length(t) is None:
                self.set_length(ref, 0)
                return
            for index in range(self.length(ref)):
                self.clear(self.element(ref, index))
        else:
            self._clear_struct(ref)

    def _clear_struct(self, ref: StorageRef) -> None:
        struct = struct_of(unalias(ref.type))
        if struct is None:
            raise Unsupported(f"cannot delete storage {ref.type}")
        for name, member_type in struct_members(struct):
            if not isinstance(member_type, MappingType):
                self.clear(self.member(ref, name))


def _bytes_of(value: Value) -> bytes:
    if isinstance(value, BytesValue):
        return bytes(value.data)
    if isinstance(value, bytes):
        return value
    raise Unsupported(f"expected bytes, got {value!r}")
