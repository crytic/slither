"""Explicit and implicit Solidity type conversions on interpreter values."""

from slither.core.solidity_types.type import Type
from slither.slithir.interpreter.errors import Panic, PanicCodes, Unsupported
from slither.slithir.interpreter.integers import wrap
from slither.slithir.interpreter.types import (
    bytes_n,
    enum_of,
    int_info,
    is_address,
    is_bool,
    is_dynamic_bytes,
    is_string,
    unalias,
)
from slither.slithir.interpreter.values import BytesValue, StorageRef, Value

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
    info = int_info(target)
    enum = enum_of(target)
    if enum is not None:
        number = _to_int(value)
        if number >= len(enum.values):
            raise Panic(PanicCodes.ENUM_CONVERSION)
        return number
    if info is not None:
        return wrap(_to_int(value), info[0], info[1])
    size = bytes_n(target)
    if size is not None:
        return _to_fixed_bytes(value, size)
    if is_address(target):
        return _to_int(value) & ADDRESS_MASK
    if is_bool(target):
        return bool(value)
    if is_dynamic_bytes(target):
        return _to_dynamic_bytes(value, target)
    return value


def coerce(value: Value, target: Type | None) -> Value:
    """Implicit conversion of a value into a variable of type `target`.

    Solidity only allows value-preserving implicit conversions, so this only changes the
    representation (e.g. a hex literal assigned to a `bytesN`, a string literal to `bytesN`).
    """
    if target is None or isinstance(value, StorageRef):
        return value
    target = unalias(target)
    if int_info(target) is not None and isinstance(value, int) and not isinstance(value, bool):
        return convert(value, target) if enum_of(target) is None else value
    if bytes_n(target) is not None and isinstance(value, int | bytes | BytesValue):
        if isinstance(value, bool):
            return value
        return convert(value, target)
    if is_address(target) and isinstance(value, int) and not isinstance(value, bool):
        return value & ADDRESS_MASK
    if is_dynamic_bytes(target) and isinstance(value, bytes):
        return BytesValue(value, is_string(target))
    return value
