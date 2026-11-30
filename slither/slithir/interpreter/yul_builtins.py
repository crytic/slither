"""The EVM builtins of inline assembly, on words (see yul.py)."""

from collections.abc import Callable
from typing import TYPE_CHECKING

from eth_utils.crypto import keccak

from slither.slithir.interpreter.errors import Revert, SelfDestructed, Unsupported, YulReturn
from slither.slithir.interpreter.frame import Frame
from slither.slithir.interpreter.machine import Log, Message
from slither.slithir.interpreter.memory import FREE_POINTER, WORD_MASK
from slither.slithir.interpreter.yul import (
    Address,
    GasLeft,
    check_number,
    check_value,
    memory_of,
    storage_written,
)

if TYPE_CHECKING:
    from slither.slithir.interpreter.interpreter import Interpreter

YulBuiltin = Callable[["Interpreter", Frame, list[int]], int | None]

ADDRESS_MASK = (1 << 160) - 1
# What gas() gives: more than any call needs (the gas of calls is not modelled)
GAS = GasLeft(1 << 62)


def _bytes_word(data: bytes) -> int:
    return int.from_bytes(data, "big")


def _padded(data: bytes, start: int, size: int) -> bytes:
    """`size` bytes of `data` from `start`, zero beyond its end (calldata, code)."""
    if start >= len(data):
        return bytes(size)
    return data[start : start + size].ljust(size, b"\0")


# Memory and hashing -------------------------------------------------------------------------


def _mload(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    word = memory_of(interp).load_word(args[0])
    # The free memory pointer
    return Address(word) if args[0] == FREE_POINTER else word


def _mstore(interp: "Interpreter", frame: Frame, args: list[int]) -> None:
    memory_of(interp).store_word(args[0], args[1])


def _mstore8(interp: "Interpreter", frame: Frame, args: list[int]) -> None:
    memory_of(interp).write(args[0], bytes([args[1] & 0xFF]))


def _mcopy(interp: "Interpreter", frame: Frame, args: list[int]) -> None:
    memory = memory_of(interp)
    memory.write(args[0], memory.read(args[1], args[2]))


def _keccak256(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    return _bytes_word(keccak(memory_of(interp).read(args[0], args[1])))


# Storage ------------------------------------------------------------------------------------


def _sload(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    return frame.storage.load(args[0])


def _sstore(interp: "Interpreter", frame: Frame, args: list[int]) -> None:
    check_value(args[1])
    frame.storage.store(args[0], args[1])
    storage_written(interp, frame)


def _tload(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    return frame.storage.load(args[0], transient=True)


def _tstore(interp: "Interpreter", frame: Frame, args: list[int]) -> None:
    check_value(args[1])
    frame.storage.store(args[0], args[1], transient=True)
    storage_written(interp, frame)


# Calldata, code and return data ---------------------------------------------------------------


def _calldataload(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    return _bytes_word(_padded(frame.message.data, args[0], 32))


def _calldatasize(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    return len(frame.message.data)


def _calldatacopy(interp: "Interpreter", frame: Frame, args: list[int]) -> None:
    destination, start, size = args
    memory_of(interp).write(destination, _padded(frame.message.data, start, size))


def _own_code(interp: "Interpreter", frame: Frame) -> bytes:
    """The code running: in a delegate call, the code of the called account."""
    if not frame.instance.deployed:
        raise Unsupported("code of a contract under construction (init code)")
    return interp.contract_code(frame.instance.contract)


def _codesize(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    return len(_own_code(interp, frame))


def _codecopy(interp: "Interpreter", frame: Frame, args: list[int]) -> None:
    destination, start, size = args
    memory_of(interp).write(destination, _padded(_own_code(interp, frame), start, size))


def _extcodecopy(interp: "Interpreter", frame: Frame, args: list[int]) -> None:
    address, destination, start, size = args
    code = interp.runtime_code(address & ADDRESS_MASK)
    memory_of(interp).write(destination, _padded(code, start, size))


def _extcodehash(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    return _bytes_word(interp.code_hash(args[0] & ADDRESS_MASK))


def _returndatasize(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    return len(interp.context.returndata)


def _returndatacopy(interp: "Interpreter", frame: Frame, args: list[int]) -> None:
    destination, start, size = args
    data = interp.context.returndata
    if start + size > len(data):
        raise Revert(b"", "returndatacopy out of bounds")
    memory_of(interp).write(destination, data[start : start + size])


# Halting ------------------------------------------------------------------------------------


def _return(interp: "Interpreter", frame: Frame, args: list[int]) -> None:
    if not frame.instance.deployed:
        raise Unsupported("return in the assembly of a constructor (sets the deployed code)")
    raise YulReturn(memory_of(interp).read(args[0], args[1]))


def _revert(interp: "Interpreter", frame: Frame, args: list[int]) -> None:
    raise Revert(memory_of(interp).read(args[0], args[1]), "revert in assembly")


def _invalid(interp: "Interpreter", frame: Frame, args: list[int]) -> None:
    raise Revert(b"", "invalid instruction")


def _selfdestruct(interp: "Interpreter", frame: Frame, args: list[int]) -> None:
    from slither.slithir.interpreter.builtins import self_destruct

    self_destruct(interp, frame, args[0] & ADDRESS_MASK)
    raise SelfDestructed()


def _log(interp: "Interpreter", frame: Frame, args: list[int]) -> None:
    check_value(*args[2:])
    data = memory_of(interp).read(args[0], args[1])
    topics = tuple(topic.to_bytes(32, "big") for topic in args[2:])
    interp.world.logs.append(Log(frame.instance.address, topics, data))


# Calls and creation ---------------------------------------------------------------------------


def _finish_call(
    interp: "Interpreter", frame: Frame, result: tuple[bool, bytes], out: tuple[int, int]
) -> int:
    """Copy at most out[1] bytes of the returned data at out[0]."""
    success, output = result
    memory_of(interp).write(out[0], output[: out[1]])
    # The callee may have changed the storage (reentrancy, delegatecall)
    storage_written(interp, frame)
    return int(success)


def _call(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    _, address, value, start, size, out, out_size = args
    check_number(start, size, out, out_size)
    check_value(address, value)
    data = memory_of(interp).read(start, size)
    message = Message(frame.instance.address, value, data, frame.message.origin)
    success, output = interp.message_call(message, address & ADDRESS_MASK)
    return _finish_call(interp, frame, (success, output), (out, out_size))


def _staticcall(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    _, address, start, size, out, out_size = args
    check_number(start, size, out, out_size)
    check_value(address)
    data = memory_of(interp).read(start, size)
    message = Message(frame.instance.address, 0, data, frame.message.origin)
    success, output = interp.message_call(message, address & ADDRESS_MASK, static=True)
    return _finish_call(interp, frame, (success, output), (out, out_size))


def _delegatecall(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    _, address, start, size, out, out_size = args
    check_number(start, size, out, out_size)
    data = memory_of(interp).read(start, size)
    message = Message(frame.message.sender, frame.message.value, data, frame.message.origin)
    success, output = interp.delegate_call(frame.instance, message, address & ADDRESS_MASK)
    return _finish_call(interp, frame, (success, output), (out, out_size))


def _create(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    value, start, size = args
    init_code = memory_of(interp).read(start, size)
    address = interp.create_from_code(frame, value, init_code, None)
    storage_written(interp, frame)
    return address


def _create2(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    value, start, size, salt = args
    init_code = memory_of(interp).read(start, size)
    address = interp.create_from_code(frame, value, init_code, salt.to_bytes(32, "big"))
    storage_written(interp, frame)
    return address


# Words and environment ----------------------------------------------------------------------


def _byte(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    index, word = args
    return (word >> (8 * (31 - index))) & 0xFF if index < 32 else 0


def _signextend(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    size, word = args
    if size >= 31:
        return word
    bit = 8 * size + 7
    mask = (1 << (bit + 1)) - 1
    return (word | (WORD_MASK - mask)) if word >> bit & 1 else word & mask


def _addmod(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    a, b, modulus = args
    return (a + b) % modulus if modulus else 0


def _mulmod(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    a, b, modulus = args
    return (a * b) % modulus if modulus else 0


def _gas(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    return GAS


def _pop(interp: "Interpreter", frame: Frame, args: list[int]) -> None:
    return None


def _balance(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    return interp.world.balances.get(args[0] & ADDRESS_MASK, 0)


def _blockhash(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
    return _bytes_word(interp.block.block_hash(args[0]))


def _block(read: Callable[["Interpreter"], int]) -> YulBuiltin:
    def builtin(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
        return read(interp)

    return builtin


def _unsupported(name: str) -> YulBuiltin:
    def builtin(interp: "Interpreter", frame: Frame, args: list[int]) -> int:
        raise Unsupported(f"{name} in assembly")

    return builtin


YUL_BUILTINS: dict[str, YulBuiltin] = {
    "mload(uint256)": _mload,
    "mstore(uint256,uint256)": _mstore,
    "mstore8(uint256,uint256)": _mstore8,
    "mcopy(uint256,uint256,uint256)": _mcopy,
    "keccak256(uint256,uint256)": _keccak256,
    "sload(uint256)": _sload,
    "sstore(uint256,uint256)": _sstore,
    "tload(uint256)": _tload,
    "tstore(uint256,uint256)": _tstore,
    "calldataload(uint256)": _calldataload,
    "calldatasize()": _calldatasize,
    "calldatacopy(uint256,uint256,uint256)": _calldatacopy,
    "codesize()": _codesize,
    "codecopy(uint256,uint256,uint256)": _codecopy,
    "extcodecopy(uint256,uint256,uint256,uint256)": _extcodecopy,
    "extcodehash(uint256)": _extcodehash,
    "returndatasize()": _returndatasize,
    "returndatacopy(uint256,uint256,uint256)": _returndatacopy,
    "return(uint256,uint256)": _return,
    "revert(uint256,uint256)": _revert,
    "invalid()": _invalid,
    "selfdestruct(uint256)": _selfdestruct,
    "log0(uint256,uint256)": _log,
    "log1(uint256,uint256,uint256)": _log,
    "log2(uint256,uint256,uint256,uint256)": _log,
    "log3(uint256,uint256,uint256,uint256,uint256)": _log,
    "log4(uint256,uint256,uint256,uint256,uint256,uint256)": _log,
    "call(uint256,uint256,uint256,uint256,uint256,uint256,uint256)": _call,
    "staticcall(uint256,uint256,uint256,uint256,uint256,uint256)": _staticcall,
    "delegatecall(uint256,uint256,uint256,uint256,uint256,uint256)": _delegatecall,
    "callcode(uint256,uint256,uint256,uint256,uint256,uint256,uint256)": _unsupported("callcode"),
    "create(uint256,uint256,uint256)": _create,
    "create2(uint256,uint256,uint256,uint256)": _create2,
    "byte(uint256,uint256)": _byte,
    "signextend(uint256,uint256)": _signextend,
    "addmod(uint256,uint256,uint256)": _addmod,
    "mulmod(uint256,uint256,uint256)": _mulmod,
    # The interpreter runs the Cancun EVM, which has no CLZ (Osaka)
    "clz(uint256)": _unsupported("clz"),
    "gas()": _gas,
    "pop(uint256)": _pop,
    "balance(uint256)": _balance,
    "blockhash(uint256)": _blockhash,
    "chainid()": _block(lambda interp: interp.block.chain_id),
    "coinbase()": _block(lambda interp: interp.block.coinbase),
    "timestamp()": _block(lambda interp: interp.block.timestamp),
    "number()": _block(lambda interp: interp.block.number),
    "difficulty()": _block(lambda interp: interp.block.prevrandao),
    "prevrandao()": _block(lambda interp: interp.block.prevrandao),
    "gaslimit()": _block(lambda interp: interp.block.gas_limit),
    "basefee()": _block(lambda interp: interp.block.base_fee),
    "gasprice()": _block(lambda interp: interp.block.gas_price),
    "msize(uint256)": _unsupported("msize"),
    "msize()": _unsupported("msize"),
    "pc()": _unsupported("pc"),
    "blobhash(uint256)": _unsupported("blobhash"),
    "blobbasefee()": _unsupported("blobbasefee"),
}

# The builtins whose arguments may be gas() (the gas of a call)
_TAKES_GAS = {"call", "staticcall", "delegatecall", "callcode", "pop"}


def check_arguments(name: str, args: list[int]) -> None:
    if name.split("(")[0] not in _TAKES_GAS:
        check_number(*args)
