"""Solidity built-in functions (`SolidityCall`)."""

import hashlib
from collections.abc import Callable
from typing import TYPE_CHECKING

from eth_utils.crypto import keccak

from slither.core.declarations.solidity_variables import (
    SolidityCustomError,
    SolidityCustomRevert,
)
from slither.core.declarations.function import Function
from slither.core.solidity_types.function_ref_type import FunctionRefType
from slither.core.solidity_types.tuple_type import TupleType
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
from slither.slithir.interpreter.conversions import coerce
from slither.slithir.interpreter.frame import Frame
from slither.slithir.interpreter.operations import static_type
from slither.slithir.interpreter.types import type_of
from slither.slithir.interpreter.values import (
    ArrayValue,
    BytesValue,
    FunctionValue,
    Value,
    bytes_of,
)
from slither.slithir.operations import SolidityCall
from slither.slithir.variables.tuple import TupleVariable

if TYPE_CHECKING:
    from slither.slithir.interpreter.interpreter import Interpreter

Builtin = Callable[["Interpreter", Frame, SolidityCall, list[Value]], Value | None]


def int_argument(value: Value) -> int:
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
    raise Revert(error_string_data(bytes_of(args[1])), "require")


def _assert(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> None:
    if not args[0]:
        raise Panic(PanicCodes.ASSERT)


def _revert(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> None:
    if not args:
        raise Revert(b"", "revert")
    raise Revert(error_string_data(bytes_of(args[0])), "revert")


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
        raise Revert(bytes_of(args[1]), "require")


def _hash_input(ir: SolidityCall, args: list[Value]) -> bytes:
    if len(args) == 1 and isinstance(args[0], BytesValue):
        return bytes(args[0].data)
    return encode_packed(args, _arg_types(ir, args))


def _keccak(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return keccak(_hash_input(ir, args))


def _erc7201(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    """The storage slot of the ERC-7201 namespace `id`:
    keccak256(abi.encode(uint256(keccak256(id)) - 1)) & ~bytes32(uint256(0xff))."""
    inner = (int.from_bytes(keccak(bytes_of(args[0])), "big") - 1) % 2**256
    return int.from_bytes(keccak(inner.to_bytes(32, "big")), "big") & ~0xFF


def _sha256(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return hashlib.sha256(_hash_input(ir, args)).digest()


def _ripemd160(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    from Crypto.Hash import RIPEMD160

    return RIPEMD160.new(_hash_input(ir, args)).digest()


def _word(value: Value) -> int:
    if isinstance(value, bytes):
        return int.from_bytes(value, "big")
    return int_argument(value)


def _ecrecover(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    """The ecrecover precompile: the signer address, or 0 for an invalid signature."""
    from slither.slithir.interpreter.precompiles import ecrecover

    digest = args[0]
    if not isinstance(digest, bytes):
        raise Unsupported(f"ecrecover digest {digest!r}")
    v, r, s = (_word(x) for x in args[1:])
    return ecrecover(digest, v, r, s) or 0


def _type_information(
    interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]
) -> Value | None:
    """`type(T)`: SlithIR already folds the member that is read (`.max`, `.selector`...)."""
    return None


def _modular(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    a, b, modulus = (int_argument(v) for v in args)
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
    selector = keccak(bytes_of(args[0]))[:4]
    rest = args[1:]
    return BytesValue(selector + abi_encode(rest, _arg_types(ir, args)[1:]))


def _abi_encode_call(
    interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]
) -> Value:
    """`abi.encodeCall(f, (a, b))`: the selector of f, then its arguments."""
    from slither.core.solidity_types.function_type import FunctionType

    pointer = args[0]
    if not isinstance(pointer, FunctionValue):
        raise Unsupported(f"abi.encodeCall of {pointer!r}")
    values: list[Value] = []
    for var, arg in zip(ir.arguments[1:], args[1:], strict=True):
        if isinstance(arg, tuple):
            values += arg
        elif isinstance(var, list) and isinstance(arg, ArrayValue):
            # The arguments written as a tuple, `()` included
            values += arg.items
        else:
            values.append(arg)
    if pointer.function is not None:
        name = pointer.function.name
        types = [type_of(p) for p in pointer.function.parameters]
    else:
        declared = getattr(ir.arguments[0], "type", None)
        if isinstance(declared, FunctionRefType):
            # `this.f` or `c.f`
            types = [type_of(p) for p in declared.function.parameters]
        elif isinstance(declared, FunctionType):
            types = [p.type for p in declared.params if p.type is not None]
        else:
            raise Unsupported(f"abi.encodeCall of {pointer!r}")
        values = [coerce(v, t) for v, t in zip(values, types, strict=True)]
        return BytesValue((pointer.selector or bytes(4)) + abi_encode(values, types))
    # Arguments convert implicitly to the parameter types (a hex literal to bytes)
    values = [coerce(v, t) for v, t in zip(values, types, strict=True)]
    return BytesValue(selector_of(name, types) + abi_encode(values, types))


def _abi_decode(
    interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]
) -> Value | None:
    lvalue = ir.lvalue
    if lvalue is None:
        return None
    raw = lvalue.type
    types = list(raw.elements) if isinstance(raw, TupleType) else [type_of(lvalue)]
    v1 = interp.coder_v1(frame.instance.contract)
    values = abi_decode(bytes_of(args[0]), types, v1, allocates=not interp.vyper)
    return tuple(values) if isinstance(lvalue, TupleVariable) else values[0]


def _concat(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    data = b"".join(bytes_of(v) for v in args)
    return BytesValue(data, ir.function.name.startswith("string"))


def _balance(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    address = int_argument(args[0]) if args else frame.instance.address
    return interp.world.balances.get(address, 0)


def _code(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return BytesValue(interp.runtime_code(int_argument(args[0])))


def _code_hash(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return interp.code_hash(int_argument(args[0]))


def _selfdestruct(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> None:
    self_destruct(interp, frame, int_argument(args[0]))
    raise SelfDestructed()


def self_destruct(interp: "Interpreter", frame: Frame, beneficiary: int) -> None:
    """EIP-6780: send the balance; delete the contract only if created in this transaction."""
    world = interp.world
    address = frame.instance.address
    created_now = address in world.created
    if beneficiary != address or created_now:
        balance = world.balances.pop(address, 0)
        if beneficiary != address:
            world.balances[beneficiary] = world.balances.get(beneficiary, 0) + balance
    if created_now:
        world.destroyed.add(address)


def _blockhash(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    return interp.block.block_hash(int_argument(args[0]))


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
    "erc7201(string)": _erc7201,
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
    "abi.encodeCall()": _abi_encode_call,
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
