"""Vyper's storage layout: no packing, every value in whole words.

- value types take one word each; signed integers are sign extended to 256 bits and
  bytesN are left aligned;
- the slot of HashMap[K, V] entry k is keccak256(slot ++ k), where Bytes and String keys are
  hashed first;
- a DynArray stores its length followed by its elements, in place; Bytes and String store their
  length followed by their data;
- struct members and array elements follow each other, each in its own words.

Shrinking a DynArray (pop, or assigning a shorter array) leaves the words past its length as
they are, like Vyper.

Vyper copies Bytes and String into storage word by word (`make_byte_array_copier`): the length,
then ceil(length / 32) data words, or always one data word when the bound of the copied
expression is at most 32 bytes. The bytes past the length in the last data word are whatever
followed the data in the source (stale memory, calldata): Vyper never reads them. The
interpreter writes the same words, with zeros past the length, and records those bytes as
unspecified.
"""

from typing import cast

from eth_utils.crypto import keccak

from slither.core.declarations.contract import Contract
from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.bounded_array_type import BoundedArrayType
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.solidity_types.mapping_type import MappingType
from slither.core.solidity_types.type import Type
from slither.slithir.interpreter.conversions import coerce
from slither.slithir.interpreter.errors import Panic, PanicCodes, Unsupported
from slither.slithir.interpreter.integers import wrap
from slither.slithir.interpreter.storage import WORD_MASK, Storage, keccak_int
from slither.slithir.interpreter.types import (
    bytes_n,
    fixed_length,
    int_info,
    is_address,
    is_bool,
    is_dynamic_bytes,
    is_value_type,
    struct_members,
    struct_of,
    unalias,
)
from slither.slithir.interpreter.values import BytesValue, StorageRef, Value

ADDRESS_MASK = (1 << 160) - 1
MAX_STORED_BYTES = 1 << 16
MAX_DECLARED_SLOTS = 1 << 12


def encode_word(value: Value, t: Type) -> int:
    """The word holding a value type, in storage and in memory."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, bytes):
        return int.from_bytes(value.ljust(32, b"\0"), "big")
    if isinstance(value, int):
        return value & WORD_MASK
    raise Unsupported(f"cannot store {value!r} as {t}")


def decode_word(word: int, t: Type) -> Value:
    t = unalias(t)
    if is_bool(t):
        return word != 0
    size = bytes_n(t)
    if size is not None:
        return word.to_bytes(32, "big")[:size]
    info = int_info(t)
    if info is not None:
        return wrap(word, info[0], info[1])
    return word & ADDRESS_MASK if is_address(t) else word


def slots_of(t: Type) -> int:
    """The number of words a value of type t occupies."""
    t = unalias(t)
    if is_value_type(t) or isinstance(t, MappingType):
        return 1
    if isinstance(t, BoundedArrayType):
        return 1 + t.max_length * slots_of(t.type)
    if isinstance(t, ArrayType):
        length = fixed_length(t)
        if length is not None:
            return length * slots_of(t.type)
    struct = struct_of(t)
    if struct is not None:
        return sum(slots_of(member) for _, member in struct_members(struct))
    if isinstance(t, ElementaryType) and t.max_length is not None:
        return 1 + (t.max_length + 31) // 32
    raise Unsupported(f"the storage size of {t} in Vyper")


def _bytes_bound(t: Type) -> int | None:
    t = unalias(t)
    return t.max_length if isinstance(t, ElementaryType) else None


def mapping_key(key: Value, key_type: Type) -> bytes:
    key = coerce(key, key_type)
    if isinstance(key, BytesValue):
        return keccak(bytes(key.data))
    return encode_word(key, key_type).to_bytes(32, "big")


class VyperStorage(Storage):
    """The storage words of a Vyper contract."""

    def __init__(self) -> None:
        super().__init__()
        # The bits of words that Vyper leaves unspecified (see the module documentation)
        self.unspecified: dict[int, int] = {}

    def store(self, slot: int, word: int, transient: bool = False) -> None:
        super().store(slot, word, transient)
        if not transient:
            self.unspecified.pop(slot & WORD_MASK, None)

    def assign(self, ref: StorageRef, value: Value, source: Type | None = None) -> None:
        if not is_dynamic_bytes(unalias(ref.type)):
            super().assign(ref, value, source)
            return
        if isinstance(value, StorageRef):
            if value == ref:
                return
            source = value.type
            value = self.to_memory(value)
        if not isinstance(value, BytesValue):
            raise Unsupported(f"cannot assign {value!r} to {ref.type}")
        bound = _bytes_bound(source) if source is not None else None
        self._copy_bytes(ref, bytes(value.data), bound or _bytes_bound(ref.type))

    def read_value(self, ref: StorageRef) -> Value:
        return decode_word(self.load(ref.slot, ref.transient), ref.type)

    def write_value(self, ref: StorageRef, value: Value) -> None:
        self.store(ref.slot, encode_word(coerce(value, ref.type), ref.type), ref.transient)

    def read_bytes(self, ref: StorageRef) -> bytes:
        length = self.load(ref.slot, ref.transient)
        if length > MAX_STORED_BYTES:
            raise Unsupported(f"reading {length} bytes from storage")
        words = [
            self.load(ref.slot + 1 + i, ref.transient).to_bytes(32, "big")
            for i in range((length + 31) // 32)
        ]
        return b"".join(words)[:length]

    def write_bytes(self, ref: StorageRef, data: bytes) -> None:
        self._copy_bytes(ref, data, _bytes_bound(ref.type))

    def _copy_bytes(self, ref: StorageRef, data: bytes, bound: int | None) -> None:
        """Store `data`, copied from an expression whose bound is `bound` bytes."""
        self.store(ref.slot, len(data), ref.transient)
        words = (len(data) + 31) // 32
        if bound is not None and 0 < bound <= 32:
            words = 1
        for index in range(words):
            chunk = data[32 * index : 32 * (index + 1)]
            slot = ref.slot + 1 + index
            self.store(slot, int.from_bytes(chunk.ljust(32, b"\0"), "big"), ref.transient)
            if len(chunk) < 32 and not ref.transient:
                self.unspecified[slot & WORD_MASK] = (1 << (8 * (32 - len(chunk)))) - 1

    def length(self, ref: StorageRef) -> int:
        t = unalias(ref.type)
        if is_dynamic_bytes(t) or isinstance(t, BoundedArrayType):
            return self.load(ref.slot, ref.transient)
        if isinstance(t, ArrayType):
            length = fixed_length(t)
            if length is not None:
                return length
        raise Unsupported(f"no length for storage {t}")

    def element(self, ref: StorageRef, index: int) -> StorageRef:
        t = unalias(ref.type)
        if not isinstance(t, ArrayType):
            raise Unsupported(f"cannot index storage {t}")
        if index < 0 or index >= self.length(ref):
            raise Panic(PanicCodes.OUT_OF_BOUNDS)
        base = ref.slot + 1 if isinstance(t, BoundedArrayType) else ref.slot
        return ref.at(t.type, base + index * slots_of(t.type))

    def mapping_entry(self, ref: StorageRef, key: Value) -> StorageRef:
        t = unalias(ref.type)
        if not isinstance(t, MappingType):
            raise Unsupported(f"not a mapping: {t}")
        if isinstance(key, StorageRef):
            # A Bytes or String key read from storage
            key = self.to_memory(key)
        data = ref.slot.to_bytes(32, "big") + mapping_key(key, t.type_from)
        return ref.at(t.type_to, keccak_int(data))

    def member(self, ref: StorageRef, name: str) -> StorageRef:
        struct = struct_of(unalias(ref.type))
        if struct is None:
            raise Unsupported(f"not a struct: {ref.type}")
        slot = ref.slot
        for member_name, member_type in struct_members(struct):
            if member_name == name:
                return ref.at(member_type, slot)
            slot += slots_of(member_type)
        raise Unsupported(f"no member {name} in {struct.name}")

    def set_length(self, ref: StorageRef, new_length: int, whole_slots: bool = False) -> None:
        t = unalias(ref.type)
        if not isinstance(t, BoundedArrayType):
            raise Unsupported(f"cannot resize {t}")
        if not 0 <= new_length <= t.max_length:
            # Appending to a full DynArray reverts
            raise Panic(PanicCodes.OUT_OF_BOUNDS)
        self.store(ref.slot, new_length, ref.transient)

    def _assign_array(self, ref: StorageRef, t: ArrayType, value: Value) -> None:
        from slither.slithir.interpreter.values import ArrayValue

        if not isinstance(value, ArrayValue):
            raise Unsupported(f"cannot assign {value!r} to {t}")
        if isinstance(t, BoundedArrayType):
            self.set_length(ref, len(value.items))
        for index, item in enumerate(value.items):
            self.assign(self.element(ref, index), item)

    def clear(self, ref: StorageRef) -> None:
        """Reset to the zero value: an empty DynArray, Bytes or String only has a zero length."""
        t = unalias(ref.type)
        if is_value_type(t) or is_dynamic_bytes(t) or isinstance(t, BoundedArrayType):
            self.store(ref.slot, 0, ref.transient)
        elif isinstance(t, ArrayType):
            for index in range(self.length(ref)):
                self.clear(self.element(ref, index))
        else:
            self._clear_struct(ref)


def _int_field(entry: dict[str, object], name: str) -> int:
    value = entry.get(name, 1)
    return value if isinstance(value, int) else 1


def declared_slots(contract: Contract) -> set[int]:
    """The slots of the state variables, from the layout the compiler reported."""
    unit = contract.compilation_unit.crytic_compile_compilation_unit
    slots: set[int] = set()
    for source_unit in unit.source_units.values():
        layout = source_unit.ast.get("layout")
        if contract.name in source_unit.contracts_names and isinstance(layout, dict):
            _collect_slots(layout.get("storage_layout", {}), slots)
    return slots


def _collect_slots(layout: object, slots: set[int]) -> None:
    if not isinstance(layout, dict):
        return
    for value in layout.values():
        if not isinstance(value, dict):
            continue
        entry = cast("dict[str, object]", value)
        if isinstance(entry.get("slot"), int):
            start, count = _int_field(entry, "slot"), _int_field(entry, "n_slots")
            if count <= MAX_DECLARED_SLOTS:
                slots.update(range(start, start + count))
        else:
            # The storage of an initialized module
            _collect_slots(entry, slots)
