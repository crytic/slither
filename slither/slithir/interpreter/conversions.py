"""Explicit and implicit Solidity type conversions on interpreter values."""

from slither.core.solidity_types.bounded_array_type import BoundedArrayType
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.solidity_types.type import Type
from slither.slithir.interpreter.errors import Panic, PanicCodes, Revert, Unsupported
from slither.slithir.interpreter.integers import wrap
from slither.slithir.interpreter.types import (
    bytes_n,
    enum_of,
    flag_limit,
    int_info,
    is_address,
    is_bool,
    is_dynamic_bytes,
    is_flag,
    is_string,
    unalias,
)
from slither.slithir.interpreter.values import ArrayValue, BytesValue, StorageRef, Value

ADDRESS_MASK = (1 << 160) - 1


def _to_int(value: Value) -> int:
    if isinstance(value, bytes):
        return int.from_bytes(value, "big")
    if isinstance(value, BytesValue):
        return int.from_bytes(value.data, "big")
    if isinstance(value, int):
        return int(value)
    raise Unsupported(f"cannot convert {value!r} to an integer")


def _to_fixed_bytes(value: Value, size: int) -> bytes:
    if isinstance(value, bytes):
        return value[:size].ljust(size, b"\0")
    if isinstance(value, BytesValue):
        return bytes(value.data[:size]).ljust(size, b"\0")
    if isinstance(value, int):
        return (value % (1 << (8 * size))).to_bytes(size, "big")
    raise Unsupported(f"cannot convert {value!r} to bytes{size}")


def _to_dynamic_bytes(value: Value, target: Type) -> Value:
    if isinstance(value, StorageRef):
        return StorageRef(target, value.slot, value.offset)
    if isinstance(value, BytesValue):
        return value
    if isinstance(value, bytes):
        return BytesValue(value, is_string(target))
    raise Unsupported(f"cannot convert {value!r} to {target}")


def convert(value: Value, target: Type) -> Value:
    """Explicit conversion `target(value)`; also used for implicit conversions."""
    target = unalias(target)
    if int_info(target) is not None:
        return _to_integer_type(value, target)
    size = bytes_n(target)
    if size is not None:
        return _to_fixed_bytes(value, size)
    if is_address(target):
        return _to_int(value) & ADDRESS_MASK
    if is_bool(target):
        return bool(value)
    return _to_dynamic_bytes(value, target) if is_dynamic_bytes(target) else value


def _to_integer_type(value: Value, target: Type) -> int:
    number = _to_int(value)
    enum = enum_of(target)
    if enum is not None:
        limit = flag_limit(target) if is_flag(target) else len(enum.values)
        if not 0 <= number < limit:
            raise Panic(PanicCodes.ENUM_CONVERSION)
        return number
    bits, signed = int_info(target) or (256, False)
    return wrap(number, bits, signed)


def coerce(value: Value, target: Type | None) -> Value:
    """Implicit conversion of a value into a variable of type `target`.

    Solidity only allows value-preserving implicit conversions, so this only changes the
    representation (e.g. a hex literal assigned to a `bytesN`, a string literal to `bytesN`).
    """
    if target is None or isinstance(value, StorageRef):
        return value
    target = unalias(target)
    is_number = isinstance(value, int) and not isinstance(value, bool)
    if is_number and (int_info(target) is not None or is_address(target)):
        return value if enum_of(target) is not None else convert(value, target)
    if bytes_n(target) is not None and (is_number or isinstance(value, bytes | BytesValue)):
        return convert(value, target)
    if is_dynamic_bytes(target) and isinstance(value, bytes):
        value = BytesValue(value, is_string(target))
    _check_bound(value, target)
    return value


def _check_bound(value: Value, target: Type) -> None:
    """Vyper checks at runtime that a value of an unbounded type (`DynArray[T, ...]` and
    `Bytes[...]` of interfaces) fits the bound of the variable that receives it."""
    if isinstance(target, BoundedArrayType) and isinstance(value, ArrayValue):
        if len(value.items) > target.max_length:
            raise Revert(b"", f"{len(value.items)} elements exceed the bound of {target}")
    elif isinstance(target, ElementaryType) and isinstance(value, BytesValue):
        if target.max_length is not None and len(value.data) > target.max_length:
            raise Revert(b"", f"{len(value.data)} bytes exceed the bound of {target}")
