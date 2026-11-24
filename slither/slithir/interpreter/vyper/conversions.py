"""Vyper's convert(): conversions that revert when the value does not fit the target type.

The rules follow Vyper's code generator (vyper/builtins/_convert.py):

- a decimal converts to an integer only if it is within the bounds of the integer before it is
  truncated toward zero: convert(255.5, uint8) reverts;
- a bytestring (bytesM, Bytes[N]) is read as a big endian number whose first bit is the sign
  when the target is signed; to a decimal it gives the raw value, which is not scaled;
- narrowing a bytesM drops its last bytes, and reverts unless they are zero.
"""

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
DECIMAL_BITS = 168


def _bytes_of(value: Value) -> bytes | None:
    if isinstance(value, BytesValue):
        return bytes(value.data)
    if isinstance(value, bytes):
        return value
    return None


def _number(value: Value) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    raise Unsupported(f"cannot convert {value!r} to a number")


def _bytes_number(data: bytes, signed: bool) -> int:
    """A bytestring as a number: big endian, its first bit the sign when `signed`."""
    number = int.from_bytes(data, "big")
    return wrap(number, 8 * len(data), True) if signed and data else number


def _checked(number: int, bits: int, signed: bool) -> int:
    if not in_range(number, bits, signed):
        raise Revert(b"", "convert: value out of range")
    return number


def _decimal_to_integer(number: int, bits: int, signed: bool) -> int:
    low = -(1 << (bits - 1)) if signed else 0
    high = (1 << (bits - 1)) - 1 if signed else (1 << bits) - 1
    if not low * DECIMAL_SCALE <= number <= high * DECIMAL_SCALE:
        raise Revert(b"", "convert: value out of range")
    quotient = abs(number) // DECIMAL_SCALE
    return quotient if number >= 0 else -quotient


def _to_decimal(value: Value) -> int:
    data = _bytes_of(value)
    number = _bytes_number(data, True) if data is not None else _number(value) * DECIMAL_SCALE
    return _checked(number, DECIMAL_BITS, True)


def _to_integer(value: Value, source: Type | None, target: Type) -> int:
    if is_decimal(target):
        return _to_decimal(value)
    bits, signed = int_info(target) or (256, False)
    data = _bytes_of(value)
    if data is not None:
        return _checked(_bytes_number(data, signed), bits, signed)
    number = _number(value)
    if source is not None and is_decimal(source):
        return _decimal_to_integer(number, bits, signed)
    if is_flag(target) and not 0 <= number < flag_limit(target):
        raise Revert(b"", "convert: not a flag value")
    return _checked(number, bits, signed)


def _to_fixed_bytes(value: Value, size: int) -> bytes:
    data = _bytes_of(value)
    if data is None:
        return (_number(value) % (1 << (8 * size))).to_bytes(size, "big")
    if any(data[size:]):
        raise Revert(b"", "convert: dropped bytes are not zero")
    return data[:size].ljust(size, b"\0")


def _to_address(value: Value) -> int:
    data = _bytes_of(value)
    number = _bytes_number(data, False) if data is not None else _number(value)
    return _checked(number, ADDRESS_BITS, False)


def vyper_convert(value: Value, source: Type | None, target: Type) -> Value:
    """convert(value, target) for a value of type source (None when unknown)."""
    target = unalias(target)
    if isinstance(value, StorageRef):
        return convert(value, target)
    if int_info(target) is not None:
        return _to_integer(value, source, target)
    if is_bool(target):
        data = _bytes_of(value)
        return any(data) if data is not None else _number(value) != 0
    size = bytes_n(target)
    if size is not None:
        return _to_fixed_bytes(value, size)
    if is_address(target):
        return _to_address(value)
    return _to_other(value, target)


def _to_other(value: Value, target: Type) -> Value:
    """Bytes and String are converted to each other; other types follow Solidity's rules."""
    data = _bytes_of(value)
    if is_dynamic_bytes(target) and data is not None:
        return BytesValue(data, is_string(target))
    return convert(value, target)
