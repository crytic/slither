"""Vyper's convert(): bounds are checked before decimals are truncated, bytestrings are read as
raw numbers whose first bit is the sign of a signed target (decimals are not scaled), and
narrowing a bytesM reverts only when a dropped byte is not zero."""

from pathlib import Path

import pytest
from eth_abi.abi import encode
from eth_utils.crypto import keccak

from slither.slithir.interpreter.difffuzz.fuzz import compile_file
from slither.slithir.interpreter.difffuzz.harness import SENDERS, DifferentialRun, contract_bytecode
from slither.slithir.interpreter.types import DECIMAL_SCALE


BYTES20 = bytes.fromhex("89c40716147e3d2355c71600000000879300009a")


CONVERSIONS = """# pragma version ^0.4.0

@external
def dec_to_u8(x: decimal) -> uint8:
    return convert(x, uint8)

@external
def dec_to_i8(x: decimal) -> int8:
    return convert(x, int8)

@external
def b1_to_dec(x: bytes1) -> decimal:
    return convert(x, decimal)

@external
def b20_to_dec(x: bytes20) -> decimal:
    return convert(x, decimal)

@external
def b32_to_dec(x: bytes32) -> decimal:
    return convert(x, decimal)

@external
def raw_to_dec(x: Bytes[4]) -> decimal:
    return convert(x, decimal)

@external
def b32_to_i128(x: bytes32) -> int128:
    return convert(x, int128)

@external
def raw_to_i8(x: Bytes[2]) -> int8:
    return convert(x, int8)

@external
def raw_to_i128(x: Bytes[4]) -> int128:
    return convert(x, int128)

@external
def b4_to_b1(x: bytes4) -> bytes1:
    return convert(x, bytes1)
"""

CALLS: list[tuple[str, str, object]] = [
    ("dec_to_u8(int168)", "int168", -2),
    ("dec_to_u8(int168)", "int168", 2555 * DECIMAL_SCALE // 10),
    ("dec_to_u8(int168)", "int168", 2549 * DECIMAL_SCALE // 10),
    ("dec_to_i8(int168)", "int168", -1285 * DECIMAL_SCALE // 10),
    ("dec_to_i8(int168)", "int168", -1279 * DECIMAL_SCALE // 10),
    ("b1_to_dec(bytes1)", "bytes1", b"\xce"),
    ("b20_to_dec(bytes20)", "bytes20", BYTES20),
    ("b32_to_dec(bytes32)", "bytes32", (0x3CE9 << 96).to_bytes(32, "big")),
    ("b32_to_dec(bytes32)", "bytes32", b"\xff" * 32),
    ("b32_to_dec(bytes32)", "bytes32", b"\x7f" + b"\0" * 31),
    ("raw_to_dec(bytes)", "bytes", b"\x80\x01"),
    ("b32_to_i128(bytes32)", "bytes32", b"\xff" * 32),
    ("b32_to_i128(bytes32)", "bytes32", b"\x80" + b"\0" * 31),
    ("raw_to_i8(bytes)", "bytes", b"\xff"),
    ("raw_to_i8(bytes)", "bytes", b"\xff\x80"),
    ("raw_to_i8(bytes)", "bytes", b""),
    ("raw_to_i128(bytes)", "bytes", b"\x80\x00"),
    ("b4_to_b1(bytes4)", "bytes4", bytes.fromhex("04000000")),
    ("b4_to_b1(bytes4)", "bytes4", bytes.fromhex("04000001")),
]


def test_conversions_match_evm(tmp_path: Path) -> None:
    pytest.importorskip("pyrevm")
    path = tmp_path / "conversions.vy"
    path.write_text(CONVERSIONS)
    slither = compile_file(path, "vyper")
    assert not isinstance(slither, str), slither
    contract = next(c for c in slither.contracts if c.name == path.stem)
    code = contract_bytecode(contract)
    assert code is not None
    run = DifferentialRun(contract)
    assert run.deploy(code) is None
    mismatches = []
    for signature, abi_type, value in CALLS:
        data = keccak(text=signature)[:4] + encode([abi_type], [value])
        mismatch = run.transact(signature, SENDERS[0], data)
        if mismatch is not None:
            mismatches.append(mismatch)
    assert mismatches == []
