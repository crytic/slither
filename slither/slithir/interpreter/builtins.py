"""Solidity built-in functions (`SolidityCall`)."""

import hashlib
from collections.abc import Callable
from typing import TYPE_CHECKING

from eth_utils.crypto import keccak

from slither.core.declarations.solidity_variables import SolidityCustomRevert
from slither.core.solidity_types.type import Type
from slither.slithir.interpreter.abi import (
    abi_decode,
    abi_encode,
    encode_packed,
    selector_of,
)
from slither.slithir.interpreter.errors import (
    Panic,
    PanicCodes,
    Revert,
    Unsupported,
    error_string_data,
)
from slither.slithir.interpreter.frame import Frame
from slither.slithir.interpreter.operations import static_type
from slither.slithir.interpreter.types import type_of
from slither.slithir.interpreter.values import BytesValue, Value
from slither.slithir.operations import SolidityCall
from slither.slithir.variables.tuple import TupleVariable

if TYPE_CHECKING:
    from slither.slithir.interpreter.interpreter import Interpreter

Builtin = Callable[["Interpreter", Frame, SolidityCall, list[Value]], Value | None]


def _bytes(value: Value) -> bytes:
    if isinstance(value, BytesValue):
        return bytes(value.data)
    if isinstance(value, bytes):
        return value
    raise Unsupported(f"expected bytes, got {value!r}")


def _int(value: Value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise Unsupported(f"expected an integer, got {value!r}")
    return value


def _arg_types(ir: SolidityCall, args: list[Value]) -> list[Type]:
    return [static_type(var, value) for var, value in zip(ir.arguments, args, strict=True)]


def _require(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> None:
    if args[0]:
        return
    if len(args) == 1:
        raise Revert(b"", "require")
    raise Revert(error_string_data(_bytes(args[1])), "require")


def _assert(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> None:
    if not args[0]:
        raise Panic(PanicCodes.ASSERT)


def _revert(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> None:
    if not args:
        raise Revert(b"", "revert")
    raise Revert(error_string_data(_bytes(args[0])), "revert")


def _custom_revert(
    interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]
) -> None:
    function = ir.function
    assert isinstance(function, SolidityCustomRevert)
    error = function.custom_error
    types = [type_of(param) for param in error.parameters]
    raise Revert(selector_of(error.name, types) + abi_encode(args, types), f"error {error.name}")


def _hash_input(ir: SolidityCall, args: list[Value]) -> bytes:
    if len(args) == 1 and isinstance(args[0], BytesValue):
        return bytes(args[0].data)
    return encode_packed(args, _arg_types(ir, args))


def _keccak(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return keccak(_hash_input(ir, args))


def _sha256(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return hashlib.sha256(_hash_input(ir, args)).digest()


def _modular(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    a, b, modulus = (_int(v) for v in args)
    if modulus == 0:
        raise Panic(PanicCodes.DIVISION_BY_ZERO)
    if ir.function.name.startswith("addmod"):
        return (a + b) % modulus
    return (a * b) % modulus


def _abi_encode(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return BytesValue(abi_encode(args, _arg_types(ir, args)))


def _abi_encode_packed(
    interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]
) -> Value:
    return BytesValue(encode_packed(args, _arg_types(ir, args)))


def _abi_encode_with_selector(
    interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]
) -> Value:
    selector = args[0]
    if not isinstance(selector, bytes):
        raise Unsupported(f"selector {selector!r}")
    rest = args[1:]
    return BytesValue(selector + abi_encode(rest, _arg_types(ir, args)[1:]))


def _abi_encode_with_signature(
    interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]
) -> Value:
    selector = keccak(_bytes(args[0]))[:4]
    rest = args[1:]
    return BytesValue(selector + abi_encode(rest, _arg_types(ir, args)[1:]))


def _abi_decode(
    interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]
) -> Value | None:
    lvalue = ir.lvalue
    if lvalue is None:
        return None
    raw = lvalue.type
    types = [t for t in raw if isinstance(t, Type)] if isinstance(raw, list) else [type_of(lvalue)]
    try:
        values = abi_decode(_bytes(args[0]), types)
    except Unsupported:
        raise
    except Exception:
        raise Revert(b"", "abi.decode failed")
    return tuple(values) if isinstance(lvalue, TupleVariable) else values[0]


def _concat(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    data = b"".join(_bytes(v) for v in args)
    return BytesValue(data, ir.function.name.startswith("string"))


def _balance(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    address = _int(args[0]) if args else frame.instance.address
    return interp.world.balances.get(address, 0)


BUILTINS: dict[str, Builtin] = {
    "require(bool)": _require,
    "require(bool,string)": _require,
    "assert(bool)": _assert,
    "revert()": _revert,
    "revert(string)": _revert,
    "keccak256()": _keccak,
    "keccak256(bytes)": _keccak,
    "sha3()": _keccak,
    "sha256()": _sha256,
    "sha256(bytes)": _sha256,
    "addmod(uint256,uint256,uint256)": _modular,
    "mulmod(uint256,uint256,uint256)": _modular,
    "abi.encode()": _abi_encode,
    "abi.encodePacked()": _abi_encode_packed,
    "abi.encodeWithSelector()": _abi_encode_with_selector,
    "abi.encodeWithSignature()": _abi_encode_with_signature,
    "abi.decode()": _abi_decode,
    "bytes.concat()": _concat,
    "string.concat()": _concat,
    "balance(address)": _balance,
    "this.balance()": _balance,
}


def solidity_call(interp: "Interpreter", frame: Frame, ir: SolidityCall) -> None:
    arguments = ir.arguments[:1] if ir.function.name == "abi.decode()" else ir.arguments
    args = [interp.materialize(frame.storage, interp.read(frame, a)) for a in arguments]
    if isinstance(ir.function, SolidityCustomRevert):
        _custom_revert(interp, frame, ir, args)
        return
    builtin = BUILTINS.get(ir.function.name)
    if builtin is None:
        raise Unsupported(f"built-in {ir.function.name}")
    result = builtin(interp, frame, ir, args)
    if ir.lvalue is not None and result is not None:
        interp.write(frame, ir.lvalue, result)
