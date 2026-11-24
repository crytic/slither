"""Vyper's convert(): conversions that revert when the value does not fit the target type."""

from slither.core.solidity_types.type import Type
from slither.slithir.interpreter.conversions import convert
from slither.slithir.interpreter.errors import Revert, Unsupported
from slither.slithir.interpreter.integers import in_range, wrap
from slither.slithir.interpreter.types import (
    DECIMAL_SCALE,
    bytes_n,
    flag_limit,
    int_info,
    is_address,
    is_bool,
    is_decimal,
    is_dynamic_bytes,
    is_flag,
    is_string,
    unalias,
)
from slither.slithir.interpreter.values import BytesValue, StorageRef, Value

ADDRESS_BITS = 160


def _number(value: Value, source: Type | None) -> int:
    """The number a value stands for (bytes are big endian, signed when the source is)."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    data = bytes(value.data) if isinstance(value, BytesValue) else value
    if not isinstance(data, bytes):
        raise Unsupported(f"cannot convert {value!r} to a number")
    return int.from_bytes(data, "big")


def _checked(number: int, bits: int, signed: bool) -> int:
    if not in_range(number, bits, signed):
        raise Revert(b"", "convert: value out of range")
    return number


def _to_integer(value: Value, source: Type | None, target: Type) -> int:
    number = _number(value, source)
    if source is not None and is_decimal(source):
        # Decimals are truncated toward zero
        number = abs(number) // DECIMAL_SCALE * (1 if number >= 0 else -1)
    if source is not None and bytes_n(source) is not None:
        size = bytes_n(source) or 32
        info = int_info(target) or (256, False)
        if info[1] and size * 8 <= info[0]:
            number = wrap(number, size * 8, True)
    if is_flag(target):
        if not 0 <= number < flag_limit(target):
            raise Revert(b"", "convert: not a flag value")
        return number
    if is_decimal(target):
        info = int_info(target) or (168, True)
        return _checked(number * DECIMAL_SCALE, info[0], info[1])
    bits, signed = int_info(target) or (256, False)
    return _checked(number, bits, signed)


def _to_fixed_bytes(value: Value, source: Type | None, size: int) -> bytes:
    if isinstance(value, bytes | BytesValue):
        data = bytes(value.data) if isinstance(value, BytesValue) else value
        if len(data) > size:
            raise Revert(b"", "convert: bytes too long")
        return data.ljust(size, b"\0")
    number = _number(value, source)
    return (number % (1 << (8 * size))).to_bytes(size, "big")


def vyper_convert(value: Value, source: Type | None, target: Type) -> Value:
    """convert(value, target) for a value of type source (None when unknown)."""
    target = unalias(target)
    if isinstance(value, StorageRef):
        return convert(value, target)
    if int_info(target) is not None:
        return _to_integer(value, source, target)
    if is_bool(target):
        return _number(value, source) != 0
    size = bytes_n(target)
    if size is not None:
        return _to_fixed_bytes(value, source, size)
    if is_address(target):
        if isinstance(value, bytes) and len(value) == 32:
            return _checked(int.from_bytes(value, "big"), ADDRESS_BITS, False)
        return _checked(_number(value, source), ADDRESS_BITS, False)
    if is_dynamic_bytes(target):
        if isinstance(value, bytes):
            return BytesValue(value, is_string(target))
        if isinstance(value, BytesValue):
            return BytesValue(value.data, is_string(target))
    return convert(value, target)
