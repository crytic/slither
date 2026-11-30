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


def _option(interp: "Interpreter", frame: Frame, option: object) -> Value | None:
    return None if option is None else interp.read(frame, option)


def _salt(interp: "Interpreter", frame: Frame, ir: SolidityCall) -> bytes | None:
    salt = _option(interp, frame, ir.call_salt)
    if salt is None:
        return None
    if isinstance(salt, int) and not isinstance(salt, bool):
        return salt.to_bytes(32, "big")
    return bytes_of(salt)


def _raw_create(interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]) -> Value:
    """raw_create(initcode, *args, value=, salt=, revert_on_failure=): the constructor
    arguments are ABI encoded after the creation code."""
    from slither.slithir.interpreter.abi import abi_decode, abi_encode
    from slither.slithir.interpreter.machine import Message
    from slither.slithir.interpreter.operations import static_type

    types = [static_type(var, v) for var, v in zip(ir.arguments[1:], args[1:], strict=True)]
    init_code = bytes_of(args[0]) + abi_encode(args[1:], types)
    contract, encoded = interp.contract_of_init_code(init_code)
    own = contract.constructor
    params = [p.type for p in own.parameters if isinstance(p.type, Type)] if own else []
    value = _option(interp, frame, ir.call_value) or 0
    creator = frame.instance.address
    address = interp.new_address(creator, _salt(interp, frame, ir), init_code)
    message = Message(creator, _int(value), b"", frame.message.origin)
    success, output = interp.create(contract, abi_decode(encoded, params), message, address)
    if not success:
        if not ir.revert_on_failure:
            return 0
        raise Revert(output, "raw_create failed")
    return address


def _create_copy_of(
    interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]
) -> Value:
    """create_copy_of(target, value=): a new account with the code of target (its immutables
    included), whose constructor does not run."""
    from slither.slithir.interpreter.machine import ContractInstance
    from slither.slithir.interpreter.vyper.storage import VyperStorage

    if ir.call_salt is not None:
        raise Unsupported("create_copy_of with a salt (its init code is Vyper's own)")
    source = interp.world.code_at(_int(args[0]))
    if source is None:
        raise Revert(b"", "create_copy_of an account without code")
    creator = frame.instance.address
    address = interp.new_address(creator, None, b"")
    value = _int(_option(interp, frame, ir.call_value) or 0)
    if interp.world.code_at(address) is not None or not interp.world.transfer(
        creator, address, value
    ):
        raise Revert(b"", "create_copy_of failed")
    copy = ContractInstance(source.contract, address, VyperStorage(), dict(source.immutables))
    interp.world.instances[address] = copy
    interp.world.nonces[address] = 1
    interp.world.created.add(address)
    interp.returned(b"")
    return address


# Vyper's EIP-1167 forwarder: a loader returning the 45 bytes after it, then the runtime code,
# which delegates every call to the target address put between its two parts
_PROXY_LOADER = bytes.fromhex("602d3d8160093d39f3")
_PROXY_PREFIX = bytes.fromhex("363d3d373d3d3d363d73")
_PROXY_SUFFIX = bytes.fromhex("5af43d82803e903d91602b57fd5bf3")


def _create_minimal_proxy_to(
    interp: "Interpreter", frame: Frame, ir: SolidityCall, args: list[Value]
) -> Value:
    """create_minimal_proxy_to(target, value=, salt=, revert_on_failure=): an account whose
    code delegates to target, so it runs the code of target on its own storage."""
    from slither.slithir.interpreter.machine import ContractInstance
    from slither.slithir.interpreter.vyper.storage import VyperStorage

    target = _int(args[0])
    source = interp.world.code_at(target)
    if source is None:
        raise Unsupported("create_minimal_proxy_to an account without code")
    runtime = _PROXY_PREFIX + target.to_bytes(20, "big") + _PROXY_SUFFIX
    creator = frame.instance.address
    address = interp.new_address(creator, _salt(interp, frame, ir), _PROXY_LOADER + runtime)
    value = _int(_option(interp, frame, ir.call_value) or 0)
    if interp.world.code_at(address) is not None or not interp.world.transfer(
        creator, address, value
    ):
        if not ir.revert_on_failure:
            return 0
        raise Revert(b"", "create_minimal_proxy_to failed")
    # The proxy runs the code of target, whose immutables are in that code
    proxy = ContractInstance(
        source.contract, address, VyperStorage(), dict(source.immutables), code=runtime
    )
    interp.world.instances[address] = proxy
    interp.world.nonces[address] = 1
    interp.world.created.add(address)
    interp.returned(b"")
    return address


VYPER_BUILTINS: dict[str, Builtin] = {
    "raw_create()": _raw_create,
    "create_copy_of()": _create_copy_of,
    "create_minimal_proxy_to()": _create_minimal_proxy_to,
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
