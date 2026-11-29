"""Solidity built-in functions (`SolidityCall`)."""

import hashlib
from collections.abc import Callable
from typing import TYPE_CHECKING

from eth_utils.crypto import keccak

from slither.core.declarations.solidity_variables import (
    SolidityCustomError,
    SolidityCustomRevert,
)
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
    SelfDestructed,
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


def _custom_error_data(
    function: SolidityCustomRevert | SolidityCustomError, args: list[Value]
) -> bytes:
    error = function.custom_error
    types = [type_of(param) for param in error.parameters]
    return selector_of(error.name, types) + abi_encode(args, types)


def _custom_revert(
    interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]
) -> None:
    function = ir.function
    assert isinstance(function, SolidityCustomRevert)
    raise Revert(_custom_error_data(function, args), f"error {function.custom_error.name}")


def _require_error(
    interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]
) -> None:
    if not args[0]:
        raise Revert(_bytes(args[1]), "require")


def _hash_input(ir: SolidityCall, args: list[Value]) -> bytes:
    if len(args) == 1 and isinstance(args[0], BytesValue):
        return bytes(args[0].data)
    return encode_packed(args, _arg_types(ir, args))


def _keccak(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return keccak(_hash_input(ir, args))


def _sha256(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return hashlib.sha256(_hash_input(ir, args)).digest()


def _ripemd160(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    from Crypto.Hash import RIPEMD160

    return RIPEMD160.new(_hash_input(ir, args)).digest()


SECP256K1_ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141


def _word(value: Value) -> int:
    if isinstance(value, bytes):
        return int.from_bytes(value, "big")
    return _int(value)


def _ecrecover(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    """The ecrecover precompile: the signer address, or 0 for an invalid signature."""
    from eth_keys import KeyAPI
    from eth_keys.exceptions import BadSignature

    digest = args[0]
    if not isinstance(digest, bytes):
        raise Unsupported(f"ecrecover digest {digest!r}")
    v_int, r_int, s_int = (_word(x) for x in args[1:])
    if v_int not in (27, 28) or not 0 < r_int < SECP256K1_ORDER or not 0 < s_int < SECP256K1_ORDER:
        return 0
    try:
        signature = KeyAPI.Signature(vrs=(v_int - 27, r_int, s_int))
        public_key = signature.recover_public_key_from_msg_hash(digest)
    except BadSignature:  # the precompile returns nothing for unrecoverable signatures
        return 0
    return int.from_bytes(public_key.to_canonical_address(), "big")


def _type_information(
    interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]
) -> Value | None:
    """`type(T)`: SlithIR already folds the member that is read (`.max`, `.selector`...)."""
    return None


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
    if isinstance(selector, BytesValue) and len(selector.data) == 4:
        selector = bytes(selector.data)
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
    values = abi_decode(_bytes(args[0]), types, interp.coder_v1(frame.instance.contract))
    return tuple(values) if isinstance(lvalue, TupleVariable) else values[0]


def _concat(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    data = b"".join(_bytes(v) for v in args)
    return BytesValue(data, ir.function.name.startswith("string"))


def _balance(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    address = _int(args[0]) if args else frame.instance.address
    return interp.world.balances.get(address, 0)


def _code(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return BytesValue(interp.runtime_code(_int(args[0])))


def _code_hash(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    """keccak of the code; keccak("") for existing accounts without code, 0 for empty ones."""
    address = _int(args[0])
    code = interp.runtime_code(address)
    world = interp.world
    exists = world.balances.get(address, 0) > 0 or world.nonces.get(address, 0) > 0
    if not code and not exists:
        return bytes(32)
    return keccak(code)


def _selfdestruct(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> None:
    """EIP-6780: send the balance; delete the contract only if created in this transaction."""
    world = interp.world
    address = frame.instance.address
    beneficiary = _int(args[0])
    created_now = address in world.created
    if beneficiary != address or created_now:
        balance = world.balances.pop(address, 0)
        if beneficiary != address:
            world.balances[beneficiary] = world.balances.get(beneficiary, 0) + balance
    if created_now:
        world.destroyed.add(address)
    raise SelfDestructed()


def _blockhash(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return interp.block.block_hash(_int(args[0]))


BUILTINS: dict[str, Builtin] = {
    "require(bool)": _require,
    "require(bool,string)": _require,
    "require(bool,error)": _require_error,
    "assert(bool)": _assert,
    "revert()": _revert,
    "revert(string)": _revert,
    "keccak256()": _keccak,
    "keccak256(bytes)": _keccak,
    "sha3()": _keccak,
    "sha256()": _sha256,
    "sha256(bytes)": _sha256,
    "ripemd160()": _ripemd160,
    "ripemd160(bytes)": _ripemd160,
    "ecrecover(bytes32,uint8,bytes32,bytes32)": _ecrecover,
    "type()": _type_information,
    "type(address)": _type_information,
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
    "code(address)": _code,
    "selfdestruct(address)": _selfdestruct,
    "suicide(address)": _selfdestruct,
    "blockhash(uint256)": _blockhash,
    "codehash(address)": _code_hash,
    "this.balance()": _balance,
}


def solidity_call(interp: "Interpreter", frame: Frame, ir: SolidityCall) -> None:
    arguments = ir.arguments
    if ir.function.name == "abi.decode()":
        arguments = arguments[:1]
    elif ir.function.name in ("type()", "type(address)"):
        arguments = []
    args = [interp.materialize(frame.storage, interp.read(frame, a)) for a in arguments]
    if isinstance(ir.function, SolidityCustomRevert):
        _custom_revert(interp, frame, ir, args)
        return
    if isinstance(ir.function, SolidityCustomError):
        assert ir.lvalue is not None
        interp.write(frame, ir.lvalue, BytesValue(bytearray(_custom_error_data(ir.function, args))))
        return
    builtin = None
    if interp.vyper:
        from slither.slithir.interpreter.vyper.builtins import VYPER_BUILTINS

        # Vyper's own builtins, and Solidity ones whose Vyper semantics differ
        builtin = VYPER_BUILTINS.get(ir.function.name)
    builtin = builtin or BUILTINS.get(ir.function.name)
    if builtin is None:
        raise Unsupported(f"built-in {ir.function.name}")
    result = builtin(interp, frame, ir, args)
    if ir.lvalue is not None and result is not None:
        interp.write(frame, ir.lvalue, result)
