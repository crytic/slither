"""Exact EVM integer semantics for Solidity arithmetic."""

from slither.slithir.interpreter.errors import Panic, PanicCodes
from slither.slithir.interpreter.types import DECIMAL_SCALE


def wrap(value: int, bits: int, signed: bool) -> int:
    value &= (1 << bits) - 1
    if signed and value >= 1 << (bits - 1):
        value -= 1 << bits
    return value


def in_range(value: int, bits: int, signed: bool) -> bool:
    if signed:
        return -(1 << (bits - 1)) <= value < 1 << (bits - 1)
    return 0 <= value < 1 << bits


def _finish(value: int, bits: int, signed: bool, checked: bool) -> int:
    if checked and not in_range(value, bits, signed):
        raise Panic(PanicCodes.OVERFLOW)
    return wrap(value, bits, signed)


def _trunc_div(a: int, b: int) -> int:
    quotient = abs(a) // abs(b)
    return quotient if (a < 0) == (b < 0) else -quotient


def _trunc_mod(a: int, b: int) -> int:
    remainder = abs(a) % abs(b)
    return -remainder if a < 0 else remainder


def _power(base: int, exponent: int, bits: int, signed: bool, checked: bool) -> int:
    if exponent < 0:
        raise Panic(PanicCodes.OVERFLOW)
    if not checked:
        return wrap(pow(base, exponent, 1 << bits), bits, signed)
    if abs(base) <= 1 or exponent <= bits:
        return _finish(base**exponent, bits, signed, checked)
    raise Panic(PanicCodes.OVERFLOW)


def _shift_left(value: int, amount: int, bits: int, signed: bool) -> int:
    if amount >= bits:
        return 0
    return wrap(value << amount, bits, signed)


def _shift_right(value: int, amount: int, bits: int, legacy_signed_shift: bool) -> int:
    if amount >= bits:
        return -1 if value < 0 and not legacy_signed_shift else 0
    if value < 0 and legacy_signed_shift:
        return _trunc_div(value, 1 << amount)
    return value >> amount


def arithmetic(op: str, a: int, b: int, kind: tuple[int, bool], checked: bool) -> int:
    """Apply `op` ("+", "-", "*", "/", "%", "**") on integers of type `kind` = (bits, signed)."""
    bits, signed = kind
    if op == "+":
        return _finish(a + b, bits, signed, checked)
    if op == "-":
        return _finish(a - b, bits, signed, checked)
    if op == "*":
        return _finish(a * b, bits, signed, checked)
    if op in ("/", "%"):
        if b == 0:
            raise Panic(PanicCodes.DIVISION_BY_ZERO)
        if op == "%":
            return _trunc_mod(a, b)
        return _finish(_trunc_div(a, b), bits, signed, checked)
    if op == "**":
        return _power(a, b, bits, signed, checked)
    raise ValueError(f"unknown arithmetic operator {op}")


def decimal_arithmetic(op: str, a: int, b: int, kind: tuple[int, bool]) -> int:
    """Vyper's decimal "*" and "/" on values scaled by 10**10, truncated toward zero."""
    bits, signed = kind
    if op == "*":
        return _finish(_trunc_div(a * b, DECIMAL_SCALE), bits, signed, True)
    if b == 0:
        raise Panic(PanicCodes.DIVISION_BY_ZERO)
    return _finish(_trunc_div(a * DECIMAL_SCALE, b), bits, signed, True)


def bitwise(op: str, a: int, b: int, kind: tuple[int, bool], legacy_signed_shift: bool) -> int:
    """Apply `op` ("&", "|", "^", "<<", ">>") on integers of type `kind` = (bits, signed)."""
    bits, signed = kind
    if op == "&":
        return wrap(a & b, bits, signed)
    if op == "|":
        return wrap(a | b, bits, signed)
    if op == "^":
        return wrap(a ^ b, bits, signed)
    if b < 0:
        raise Panic(PanicCodes.OVERFLOW)
    if op == "<<":
        return _shift_left(a, b, bits, signed)
    if op == ">>":
        return wrap(_shift_right(a, b, bits, legacy_signed_shift), bits, signed)
    raise ValueError(f"unknown bitwise operator {op}")
