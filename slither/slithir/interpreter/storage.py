"""Account storage as 256-bit words, accessed through the Solidity storage layout."""

from eth_utils.crypto import keccak

from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.function_type import FunctionType
from slither.core.solidity_types.mapping_type import MappingType
from slither.core.solidity_types.type import Type
from slither.slithir.interpreter.abi import external_function_bytes, external_function_value
from slither.slithir.interpreter.conversions import coerce
from slither.slithir.interpreter.errors import Panic, PanicCodes, StackOverflow, Unsupported
from slither.slithir.interpreter.integers import wrap
from slither.slithir.interpreter.types import (
    bytes_n,
    can_contain,
    element_location,
    fixed_length,
    int_info,
    is_bool,
    is_cyclic,
    is_dynamic_bytes,
    is_string,
    is_value_type,
    storage_slots,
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
    bytes_of,
)

WORD_MASK = (1 << 256) - 1
MAX_CLEARED_ELEMENTS = 4096
MAX_STORED_BYTES = 1 << 20
# Nested copy functions that surely overflow the 1024 words of the EVM stack: each frame holds
# at least its return address and its two slots
MAX_COPY_DEPTH = 1024 // 3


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


def encoded_length(word: int) -> int:
    """The length of the `bytes` or `string` whose storage slot holds `word`; an invalid
    encoding (a short array of 32 bytes or more, a long one of less, written by assembly)
    panics with 0x22."""
    long = word & 1 == 1
    length = (word - 1) // 2 if long else (word & 0xFF) // 2
    if long != (length >= 32):
        raise Panic(PanicCodes.STORAGE_ENCODING)
    return length


class Storage:
    """The storage words of one account; untouched words read as zero."""

    def __init__(self, whole_struct_slots: bool = False, overlap_guard: bool = False) -> None:
        """`whole_struct_slots`: `delete` of a struct zeroes the slots it spans, the bits no
        member uses included (via-IR); the legacy code generator zeroes each member.
        `overlap_guard`: a storage copy of a recursive type snapshots its source when the
        target contains it (solc >= 0.8.39), see assign."""
        self.whole_struct_slots = whole_struct_slots
        self.overlap_guard = overlap_guard
        self.words: dict[int, int] = {}
        # The number of SSTORE and TSTORE, which a static call may not execute (even when they
        # write the value already stored)
        self.writes = 0
        # The transient storage (EIP-1153), cleared at the end of each transaction
        self.transient_words: dict[int, int] = {}

    def space(self, transient: bool) -> dict[int, int]:
        return self.transient_words if transient else self.words

    def load(self, slot: int, transient: bool = False) -> int:
        return self.space(transient).get(slot & WORD_MASK, 0)

    def store(self, slot: int, word: int, transient: bool = False) -> None:
        self.writes += 1
        self.space(transient)[slot & WORD_MASK] = word & WORD_MASK

    # Value types -------------------------------------------------------------------------

    def read_value(self, ref: StorageRef) -> Value:
        size = value_type_size(ref.type)
        raw = (self.load(ref.slot, ref.transient) >> (8 * ref.offset)) & ((1 << (8 * size)) - 1)
        return decode_value_word(raw, ref.type)

    def write_value(self, ref: StorageRef, value: Value) -> None:
        size = value_type_size(ref.type)
        mask = ((1 << (8 * size)) - 1) << (8 * ref.offset)
        raw = encode_value_word(coerce(value, ref.type), ref.type) << (8 * ref.offset)
        word = (self.load(ref.slot, ref.transient) & ~mask) | (raw & mask)
        self.store(ref.slot, word, ref.transient)

    # bytes and string --------------------------------------------------------------------

    def read_bytes(self, ref: StorageRef) -> bytes:
        transient = ref.transient
        word = self.load(ref.slot, transient)
        length = encoded_length(word)
        if word & 1 == 0:
            return word.to_bytes(32, "big")[:length]
        if length > MAX_STORED_BYTES:
            raise Unsupported(f"reading {length} bytes from storage")
        base = keccak_int(ref.slot.to_bytes(32, "big"))
        chunks = [
            self.load(base + i, transient).to_bytes(32, "big") for i in range((length + 31) // 32)
        ]
        return b"".join(chunks)[:length]

    def write_bytes(self, ref: StorageRef, data: bytes) -> None:
        transient = ref.transient
        word = self.load(ref.slot, transient)
        old_length = encoded_length(word)
        base = keccak_int(ref.slot.to_bytes(32, "big"))
        if word & 1:
            if old_length > MAX_STORED_BYTES:
                raise Unsupported(f"overwriting {old_length} bytes in storage")
            for i in range((old_length + 31) // 32):
                self.store(base + i, 0, transient)
        if len(data) < 32:
            short = int.from_bytes(data.ljust(31, b"\0") + bytes([2 * len(data)]), "big")
            self.store(ref.slot, short, transient)
            return
        self.store(ref.slot, 2 * len(data) + 1, transient)
        for i in range(0, len(data), 32):
            chunk = int.from_bytes(data[i : i + 32].ljust(32, b"\0"), "big")
            self.store(base + i // 32, chunk, transient)

    # Navigation --------------------------------------------------------------------------

    def length(self, ref: StorageRef) -> int:
        t = unalias(ref.type)
        if is_dynamic_bytes(t):
            return len(self.read_bytes(ref))
        if isinstance(t, ArrayType):
            fixed = fixed_length(t)
            return fixed if fixed is not None else self.load(ref.slot, ref.transient)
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
        return ref.at(t.type, base + delta, offset)

    def mapping_entry(self, ref: StorageRef, key: Value) -> StorageRef:
        t = unalias(ref.type)
        if not isinstance(t, MappingType):
            raise Unsupported(f"not a mapping: {t}")
        data = mapping_key_bytes(key, t.type_from) + ref.slot.to_bytes(32, "big")
        return ref.at(t.type_to, keccak_int(data))

    def member(self, ref: StorageRef, name: str) -> StorageRef:
        struct = struct_of(unalias(ref.type))
        if struct is None:
            raise Unsupported(f"not a struct: {ref.type}")
        layout, _ = struct_layout(struct)
        delta, offset = layout[name]
        member_type = dict(struct_members(struct))[name]
        return ref.at(member_type, ref.slot + delta, offset)

    def set_length(self, ref: StorageRef, new_length: int, whole_slots: bool = False) -> None:
        """Resize a dynamic array; `whole_slots`: the slots past the new end are cleared whole,
        the bits that assembly set included (solc's resize; pop clears only the element)."""
        t = unalias(ref.type)
        if is_dynamic_bytes(t):
            if new_length > MAX_CLEARED_ELEMENTS:
                raise Unsupported(f"resizing bytes to {new_length} bytes")
            data = self.read_bytes(ref)
            self.write_bytes(ref, data[:new_length].ljust(new_length, b"\0"))
            return
        if not isinstance(t, ArrayType) or fixed_length(t) is not None:
            raise Unsupported(f"cannot resize {t}")
        old_length = self.load(ref.slot, ref.transient)
        if new_length >= old_length:
            pass
        elif (
            whole_slots and is_value_type(t.type)
        ) or old_length - new_length > MAX_CLEARED_ELEMENTS:
            self._clear_slot_range(ref, t.type, new_length, old_length, whole_slots)
        else:
            for index in range(new_length, old_length):
                self.clear(self.element(ref, index))
        self.store(ref.slot, new_length, ref.transient)

    def _clear_slot_range(
        self, ref: StorageRef, elem: Type, start: int, end: int, whole_slots: bool
    ) -> None:
        """Clear elements [start, end) of an array like solc: the slots after the slot of
        element `start` whole, which wrap at 2**256 (an empty range when the end slot wraps
        below the start slot), and in that slot the elements, or with `whole_slots` every byte
        from the one of `start` on."""
        if not is_value_type(elem):
            raise Unsupported(f"shrinking an array of {end - start} {elem} elements")
        size = value_type_size(elem)
        per_slot = 32 // size
        first_full = -(-start // per_slot)
        base = keccak_int(ref.slot.to_bytes(32, "big"))
        if start % per_slot and not whole_slots:
            for index in range(start, min(end, first_full * per_slot)):
                self.clear(self.element(ref, index))
        elif start % per_slot:
            slot = base + start // per_slot
            kept = (1 << (8 * size * (start % per_slot))) - 1
            self.store(slot, self.load(slot, ref.transient) & kept, ref.transient)
        first = (base + first_full) & WORD_MASK
        last = (base - (-end // per_slot)) & WORD_MASK
        words = self.space(ref.transient)
        for slot in [s for s in words if first <= s < last]:
            words[slot] = 0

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
            if is_cyclic(ref.type) and not value.transient:
                self._assign_cyclic(ref, value)
                return
            value = self.to_memory(value)
        t = unalias(ref.type)
        if is_value_type(t):
            self.write_value(ref, value)
        elif is_dynamic_bytes(t):
            self.write_bytes(ref, bytes_of(value))
        elif isinstance(t, ArrayType):
            self._assign_array(ref, t, value)
        elif struct_of(t) is not None:
            self._assign_struct(ref, value)
        else:
            raise Unsupported(f"cannot assign to storage {t}")

    def _assign_cyclic(self, ref: StorageRef, source: StorageRef) -> None:
        """solc copies a value of a recursive type between storage locations directly, slot by
        slot from the live source; since 0.8.39 it first snapshots the source to memory when
        the target contains it. When the source contains the target, the direct copy grows the
        target as it reads it and never ends."""
        if ref.slot == source.slot:
            return
        if self.overlap_guard and self.contains(ref, source):
            self.assign(ref, self.to_memory(source))
            return
        self._copy_directly(ref, source, 0)

    def contains(self, target: StorageRef, source: StorageRef) -> bool:
        """solc's target_contains_source: whether `source` starts in the span of `target` or
        in the data of a dynamic array below it, descending only into the members and
        elements that can hold a value of the type of `source`. Spans wrap at 2**256."""
        t = unalias(target.type)
        if isinstance(t, ArrayType):
            length = self.length(target)
            data = target.slot
            if fixed_length(t) is None:
                data = keccak_int(target.slot.to_bytes(32, "big"))
            stride = storage_slots(t.type)
            if (source.slot - data) % 2**256 < (length * stride) % 2**256:
                return True
            for index in range(length):
                if index >= MAX_CLEARED_ELEMENTS:
                    raise Unsupported(f"overlap check over {length} storage elements")
                if self.contains(target.at(t.type, data + index * stride), source):
                    return True
            return False
        if (source.slot - target.slot) % 2**256 < storage_slots(t):
            return True
        struct = struct_of(t)
        assert struct is not None
        for name, member_type in struct_members(struct):
            if can_contain(member_type, source.type):
                if self.contains(self.member(target, name), source):
                    return True
        return False

    def _copy_directly(self, ref: StorageRef, source: StorageRef, depth: int) -> None:
        """solc's storage to storage copy without the overlap guard: a dynamic target is
        resized first, then the elements or members are copied one by one."""
        if not is_cyclic(ref.type):
            self.assign(ref, self.to_memory(source))
            return
        if ref.slot == source.slot:
            return
        if depth > MAX_COPY_DEPTH:
            raise StackOverflow()
        t = unalias(ref.type)
        if isinstance(t, ArrayType):
            self._copy_array_directly(ref, t, source, depth)
            return
        struct = struct_of(t)
        assert struct is not None
        for name, member_type in struct_members(struct):
            if not isinstance(member_type, MappingType):
                self._copy_directly(self.member(ref, name), self.member(source, name), depth + 1)

    def _copy_array_directly(
        self, ref: StorageRef, t: ArrayType, source: StorageRef, depth: int
    ) -> None:
        length = self.length(source)
        if length > MAX_CLEARED_ELEMENTS:
            raise Unsupported(f"copying a storage array of {length} elements")
        if fixed_length(t) is None:
            self.set_length(ref, length)
        source_type = unalias(source.type)
        assert isinstance(source_type, ArrayType)
        target_data, source_data = self._data_slot(ref, t), self._data_slot(source, source_type)
        stride = storage_slots(t.type)
        for index in range(length):
            self._copy_directly(
                ref.at(t.type, target_data + index * stride),
                source.at(source_type.type, source_data + index * stride),
                depth + 1,
            )
        for index in range(length, self.length(ref)):
            self.clear(self.element(ref, index))

    @staticmethod
    def _data_slot(ref: StorageRef, t: ArrayType) -> int:
        if fixed_length(t) is None:
            return keccak_int(ref.slot.to_bytes(32, "big"))
        return ref.slot

    def _assign_array(self, ref: StorageRef, t: ArrayType, value: Value) -> None:
        if not isinstance(value, ArrayValue):
            raise Unsupported(f"cannot assign {value!r} to {t}")
        if fixed_length(t) is None:
            self.set_length(ref, len(value.items))
        if is_value_type(t.type) and value_type_size(t.type) < 32:
            self._zero_packed_slots(ref, t, len(value.items))
        for index, item in enumerate(value.items):
            self.assign(self.element(ref, index), item)
        for index in range(len(value.items), self.length(ref)):
            self.clear(self.element(ref, index))

    def _zero_packed_slots(self, ref: StorageRef, t: ArrayType, length: int) -> None:
        """solc writes the slots of packed elements whole: the bytes no element uses become
        zero, even when assembly wrote them."""
        base = ref.slot
        if fixed_length(t) is None:
            base = keccak_int(ref.slot.to_bytes(32, "big"))
        per_slot = 32 // value_type_size(t.type)
        for slot in range(base, base + -(-length // per_slot)):
            self.store(slot, 0, ref.transient)

    def _assign_struct(self, ref: StorageRef, value: Value) -> None:
        if not isinstance(value, StructValue):
            raise Unsupported(f"cannot assign {value!r} to struct {ref.type}")
        for name, item in value.fields.items():
            self.assign(self.member(ref, name), item)

    def clear(self, ref: StorageRef) -> None:
        """`delete ref`: reset to the zero value (mappings are left untouched)."""
        t = unalias(ref.type)
        if isinstance(t, MappingType):
            return
        if is_value_type(t):
            self.write_value(ref, 0 if bytes_n(t) is None else bytes(bytes_n(t) or 0))
        elif is_dynamic_bytes(t):
            self.write_bytes(ref, b"")
        elif isinstance(t, ArrayType):
            if fixed_length(t) is None:
                self.set_length(ref, 0, whole_slots=True)
                return
            if is_value_type(t.type):
                # solc zeroes the slots of the elements whole, bits that assembly set included
                for slot in range(ref.slot, ref.slot + storage_slots(t)):
                    self.store(slot, 0, ref.transient)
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
        if self.whole_struct_slots:
            for slot in range(ref.slot, ref.slot + storage_slots(ref.type)):
                self.store(slot, 0, ref.transient)
