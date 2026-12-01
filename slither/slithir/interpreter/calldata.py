"""Calldata parameters of external functions, decoded lazily as solc's ABI coder v2 does.

At the entry point, solc checks the head of each parameter: where a dynamic one starts, and that
the items of an array (or the bytes of a `bytes`) fit in the calldata. It checks an item when it
is read: the offset of a dynamically encoded item, the length of an item that has one, and the
value of a value type. Copying a parameter to memory, or encoding it, reads every item.

The items of a calldata array and the members of a calldata struct are decoded when they are
read (CalldataItems, CalldataFields), with the checks of solc's `access_calldata_tail`.
Unlike solc's legacy code generator, which cleans them, a copy to memory rejects dirty value
types in both pipelines.
"""

from collections.abc import Iterator, MutableMapping, MutableSequence, Sequence
from typing import overload

from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.type import Type
from slither.slithir.interpreter.abi import abi_decode, is_dynamic, is_word, static_size
from slither.slithir.interpreter.errors import InterpreterError, Revert
from slither.slithir.interpreter.types import (
    fixed_length,
    is_dynamic_bytes,
    is_string,
    struct_members,
    struct_of,
    unalias,
)
from slither.slithir.interpreter.values import ArrayValue, BytesValue, StructValue, Value

_WORD = 32
_MODULUS = 2**256
# The largest offset or length solc's decoder accepts
_MAX_LENGTH = 2**64 - 1


def is_lazy(location: object, t: Type) -> bool:
    """Whether a parameter is decoded lazily: a calldata array, `bytes`, `string` or struct."""
    return location == "calldata" and not is_word(unalias(t))


def in_calldata(value: Value) -> bool:
    """Whether value is a calldata array or struct (whose items are decoded when read)."""
    if isinstance(value, ArrayValue):
        return isinstance(value.items, CalldataItems)
    return isinstance(value, StructValue) and isinstance(value.fields, CalldataFields)


def decode_arguments(
    data: bytes, locations: Sequence[object], types: Sequence[Type]
) -> list[Value]:
    """The arguments of an external function from `data` (the calldata after the selector):
    the lazy ones (see is_lazy) are checked as solc checks them at the entry point, the others
    are decoded and checked whole."""
    heads = sum(_head_size(t) for t in types)
    if len(data) < heads:
        raise Revert(b"", "ABI data too short for its static part")
    values: list[Value] = []
    head = 0
    for location, t in zip(locations, types, strict=True):
        if is_lazy(location, t):
            values.append(_lazy_parameter(data, t, head))
        else:
            values.append(_parameter(data, t, head))
        head += _head_size(t)
    return values


def _head_size(t: Type) -> int:
    return _WORD if is_dynamic(t) else static_size(t)


def _parameter(data: bytes, t: Type, head: int) -> Value:
    if not is_dynamic(t):
        return abi_decode(data[head : head + static_size(t)], [t])[0]
    # The encoding of the value alone: its offset, then its data, decoded into memory
    offset = _load(data, head)
    return abi_decode(_WORD.to_bytes(_WORD, "big") + data[offset:], [t], allocates=True)[0]


def _lazy_parameter(data: bytes, t: Type, head: int) -> Value:
    if not is_dynamic(t):
        return calldata_value(data, t, head)
    offset = _load(data, head)
    if offset > _MAX_LENGTH:
        raise Revert(b"", f"calldata offset {offset} out of range")
    _check_parameter(data, unalias(t), offset)
    return calldata_value(data, t, offset)


def _check_parameter(data: bytes, t: Type, offset: int) -> None:
    """solc's abi_decode of a dynamic calldata parameter starting at `offset`."""
    end = len(data)
    if not isinstance(t, ArrayType) and not is_dynamic_bytes(t):
        if end - offset < static_size(t):
            raise Revert(b"", "calldata struct runs past the end of the data")
        return
    if not offset + 31 < end:
        raise Revert(b"", f"calldata array at {offset} past the end of the data")
    if _has_length(t):
        length = _load(data, offset)
        if length > _MAX_LENGTH:
            raise Revert(b"", f"calldata length {length} out of range")
        items_end = offset + _WORD + length * _stride(t)
    else:
        # A static array of dynamically encoded items: their offsets
        assert isinstance(t, ArrayType)
        items_end = offset + (fixed_length(t) or 0) * _WORD
    if items_end > end:
        raise Revert(b"", "calldata array runs past the end of the data")


def _has_length(t: Type) -> bool:
    """`bytes`, `string` or a dynamic array, encoded after their length."""
    return is_dynamic_bytes(t) or (isinstance(t, ArrayType) and fixed_length(t) is None)


def _stride(t: Type) -> int:
    """The size of an item of `bytes` or of an array in its encoding."""
    if is_dynamic_bytes(t):
        return 1
    assert isinstance(t, ArrayType)
    return _WORD if is_dynamic(t.type) else static_size(t.type)


def _load(data: bytes, position: int) -> int:
    """calldataload: the word at `position`, zero past the end of the data."""
    word = data[position : position + _WORD] if position < len(data) else b""
    return int.from_bytes(word.ljust(_WORD, b"\0"), "big")


def _signed(word: int) -> int:
    word %= _MODULUS
    return word - _MODULUS if word >= _MODULUS // 2 else word


def _tail(data: bytes, t: Type, base: int, pointer: int) -> int:
    """solc's access_calldata_tail: where the dynamically encoded item whose offset (from
    `base`) is at `pointer` starts, once checked."""
    end = len(data)
    relative = _load(data, pointer)
    if not _signed(relative) < _signed(end - base - (_tail_size(t) - 1)):
        raise Revert(b"", f"calldata offset {relative} past the end of the data")
    address = (base + relative) % _MODULUS
    if _has_length(unalias(t)):
        length = _load(data, address)
        if length > _MAX_LENGTH:
            raise Revert(b"", f"calldata length {length} out of range")
        items = (address + _WORD) % _MODULUS
        if _signed(items) > _signed(end - length * _stride(unalias(t))):
            raise Revert(b"", "calldata array runs past the end of the data")
    return address


def _tail_size(t: Type) -> int:
    """solc's calldataEncodedTailSize: the bytes the head of a dynamically encoded item takes
    where its offset points (its length, or the heads of its items or members)."""
    t = unalias(t)
    if _has_length(t):
        return _WORD
    if isinstance(t, ArrayType):
        return (fixed_length(t) or 0) * _head_size(t.type)
    struct = struct_of(t)
    assert struct is not None
    return sum(_head_size(member_type) for _, member_type in struct_members(struct))


def _item(data: bytes, t: Type, base: int, pointer: int) -> Value:
    """The item of type `t` whose head is at `pointer`, in a tuple whose heads start at `base`."""
    if is_dynamic(t):
        return calldata_value(data, t, _tail(data, t, base, pointer))
    return calldata_value(data, t, pointer)


def calldata_value(data: bytes, t: Type, position: int) -> Value:
    """The value of type `t` encoded at `position` (the length of an item that has one)."""
    t = unalias(t)
    if is_dynamic_bytes(t):
        length = _load(data, position)
        start = position + _WORD
        return BytesValue(data[start : start + length], is_string(t))
    if isinstance(t, ArrayType):
        length = fixed_length(t)
        start = position
        if length is None:
            length, start = _load(data, position), position + _WORD
        return ArrayValue(t.type, CalldataItems(data, t.type, start, range(length)))
    struct = struct_of(t)
    if struct is not None:
        return StructValue(t, CalldataFields(data, struct_members(struct), position))
    return abi_decode(_load(data, position).to_bytes(_WORD, "big"), [t])[0]


class CalldataItems(MutableSequence[Value]):
    """The items of a calldata array, decoded and checked when read; `indices` are the ones of
    the array whose items start at `start` (a slice is a part of them)."""

    def __init__(self, data: bytes, item_type: Type, start: int, indices: range) -> None:
        self._data = data
        self._type = item_type
        self._start = start
        self._indices = indices
        self._stride = _WORD if is_dynamic(item_type) else static_size(item_type)

    def __len__(self) -> int:
        return len(self._indices)

    @overload
    def __getitem__(self, index: int) -> Value: ...

    @overload
    def __getitem__(self, index: slice) -> "CalldataItems": ...

    def __getitem__(self, index: int | slice) -> "Value | CalldataItems":
        if isinstance(index, slice):
            return CalldataItems(self._data, self._type, self._start, self._indices[index])
        pointer = self._start + self._indices[index] * self._stride
        return _item(self._data, self._type, self._start, pointer)

    def __iter__(self) -> Iterator[Value]:
        for index in range(len(self)):
            yield self[index]

    def __setitem__(self, index: object, value: object) -> None:
        raise InterpreterError("calldata is read-only")

    def __delitem__(self, index: object) -> None:
        raise InterpreterError("calldata is read-only")

    def insert(self, index: int, value: Value) -> None:
        raise InterpreterError("calldata is read-only")


class CalldataFields(MutableMapping[str, Value]):
    """The members of a calldata struct, decoded and checked when read."""

    def __init__(self, data: bytes, members: list[tuple[str, Type]], start: int) -> None:
        self._data = data
        self._start = start
        self._heads: dict[str, tuple[Type, int]] = {}
        head = start
        for name, member_type in members:
            self._heads[name] = (member_type, head)
            head += _head_size(member_type)

    def __getitem__(self, name: str) -> Value:
        member_type, pointer = self._heads[name]
        return _item(self._data, member_type, self._start, pointer)

    def __iter__(self) -> Iterator[str]:
        return iter(self._heads)

    def __len__(self) -> int:
        return len(self._heads)

    def __setitem__(self, name: str, value: Value) -> None:
        raise InterpreterError("calldata is read-only")

    def __delitem__(self, name: str) -> None:
        raise InterpreterError("calldata is read-only")
