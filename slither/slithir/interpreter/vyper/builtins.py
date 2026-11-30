"""Vyper built-in functions that SlithIR keeps as calls (SolidityCall)."""

import math
from collections.abc import Callable
from typing import TYPE_CHECKING

from slither.core.solidity_types.type import Type
from slither.slithir.interpreter.errors import Revert, Unsupported
from slither.slithir.interpreter.frame import Frame
from slither.slithir.interpreter.integers import in_range, wrap
from slither.slithir.interpreter.types import DECIMAL_SCALE, int_info, is_string
from slither.slithir.interpreter.values import (
    bytes_of,
    ArrayValue,
    BytesValue,
    Value,
    default_value,
)
from slither.slithir.operations import SolidityCall

if TYPE_CHECKING:
    from slither.slithir.interpreter.interpreter import Interpreter

Builtin = Callable[["Interpreter", Frame, SolidityCall, list[Value]], Value | None]


def _int(value: Value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise Unsupported(f"expected an integer, got {value!r}")
    return value


def _result_type(ir: SolidityCall) -> Type:
    lvalue = ir.lvalue
    t = lvalue.type if lvalue is not None else None
    if not isinstance(t, Type):
        raise Unsupported(f"{ir.function.name} without a result type")
    return t


def _kind(ir: SolidityCall) -> tuple[int, bool]:
    return int_info(_result_type(ir)) or (256, False)


def _trunc_div(a: int, b: int) -> int:
    quotient = abs(a) // abs(b)
    return quotient if (a < 0) == (b < 0) else -quotient


def _unsafe(op: Callable[[int, int], int]) -> Builtin:
    """unsafe_add, unsafe_sub, unsafe_mul: the result wraps around."""

    def apply(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
        bits, signed = _kind(ir)
        return wrap(op(_int(args[0]), _int(args[1])), bits, signed)

    return apply


def _unsafe_div(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    """Division by zero gives zero, like the EVM."""
    bits, signed = _kind(ir)
    a, b = _int(args[0]), _int(args[1])
    return 0 if b == 0 else wrap(_trunc_div(a, b), bits, signed)


def _min(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return min(_int(args[0]), _int(args[1]))


def _max(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return max(_int(args[0]), _int(args[1]))


def _pow_mod256(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return pow(_int(args[0]), _int(args[1]), 1 << 256)


def _isqrt(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return math.isqrt(_int(args[0]))


def _abs(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    bits, signed = _kind(ir)
    result = abs(_int(args[0]))
    if not in_range(result, bits, signed):
        raise Revert(b"", "abs overflows")
    return result


def _empty(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return default_value(_result_type(ir))


def _contains(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    """x in array"""
    array, item = args
    if not isinstance(array, ArrayValue):
        raise Unsupported(f"in on {array!r}")
    return any(element == item for element in array.items)


def _raw_revert(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> None:
    raise Revert(bytes_of(args[0]), "raw_revert")


def _slice(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    data = bytes_of(args[0])
    start, length = _int(args[1]), _int(args[2])
    if start + length > len(data):
        raise Revert(b"", "slice out of bounds")
    return BytesValue(data[start : start + length], is_string(_result_type(ir)))


def _concat(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    data = b"".join(bytes_of(arg) for arg in args)
    return BytesValue(data, is_string(_result_type(ir)))


def _floor(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return _int(args[0]) // DECIMAL_SCALE


def _ceil(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return -(-_int(args[0]) // DECIMAL_SCALE)


def _uint2str(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return BytesValue(str(_int(args[0])).encode(), True)


def _blockhash(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    """Unlike Solidity's, Vyper's blockhash reverts outside the 256 blocks before this one."""
    number = _int(args[0])
    current = interp.block.number
    if not current - 256 <= number < current:
        raise Revert(b"", "blockhash of a block out of range")
    return interp.block.block_hash(number)


def _raw_log(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> None:
    """raw_log(topics, data): a log with these topics (bytes32 each) and data."""
    from slither.slithir.interpreter.machine import Log

    topics = args[0]
    if not isinstance(topics, ArrayValue):
        raise Unsupported(f"raw_log topics {topics!r}")
    words = tuple(
        topic.to_bytes(32, "big") if isinstance(topic, int) else bytes_of(topic).rjust(32, b"\0")
        for topic in topics.items
    )
    interp.world.logs.append(Log(frame.instance.address, words, bytes_of(args[1])))


def _bound(use_max: bool) -> Builtin:
    """max_value(T) and min_value(T) of the types the frontend does not fold (decimal)."""

    def builtin(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
        info = int_info(_result_type(ir))
        if info is None:
            raise Unsupported(f"{ir.function.name} of {_result_type(ir)}")
        bits, signed = info
        if use_max:
            return (1 << (bits - 1)) - 1 if signed else (1 << bits) - 1
        return -(1 << (bits - 1)) if signed else 0

    return builtin


VYPER_BUILTINS: dict[str, Builtin] = {
    "raw_log()": _raw_log,
    "max_value()": _bound(True),
    "min_value()": _bound(False),
    "blockhash(uint256)": _blockhash,
    "unsafe_add()": _unsafe(lambda a, b: a + b),
    "unsafe_sub()": _unsafe(lambda a, b: a - b),
    "unsafe_mul()": _unsafe(lambda a, b: a * b),
    "unsafe_div()": _unsafe_div,
    "min()": _min,
    "max()": _max,
    "pow_mod256()": _pow_mod256,
    "isqrt()": _isqrt,
    "abs()": _abs,
    "empty()": _empty,
    "vyper.contains()": _contains,
    "raw_revert(bytes)": _raw_revert,
    "slice()": _slice,
    "concat()": _concat,
    "floor()": _floor,
    "ceil()": _ceil,
    "uint2str()": _uint2str,
}
