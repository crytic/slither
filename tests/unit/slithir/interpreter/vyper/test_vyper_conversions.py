"""Vyper's convert(): bounds are checked before decimals are truncated, bytestrings are read as
raw numbers whose first bit is the sign of a signed target (decimals are not scaled), and
narrowing a bytesM reverts only when a dropped byte is not zero."""

from pathlib import Path

import pytest
from eth_abi.abi import encode
from eth_utils.crypto import keccak

from slither.core.solidity_types.elementary_type import ElementaryType
from slither.slithir.interpreter.difffuzz.fuzz import compile_file
from slither.slithir.interpreter.difffuzz.harness import SENDERS, DifferentialRun, contract_bytecode
from slither.slithir.interpreter.errors import Revert
from slither.slithir.interpreter.types import DECIMAL, DECIMAL_SCALE
from slither.slithir.interpreter.values import BytesValue, Value
from slither.slithir.interpreter.vyper.conversions import vyper_convert


DECIMAL_T = ElementaryType(DECIMAL)
BYTES20 = bytes.fromhex("89c40716147e3d2355c71600000000879300009a")


def _t(name: str) -> ElementaryType:
    return ElementaryType(name)


@pytest.mark.parametrize(
    ("raw", "target", "expected"),
    [
        (-15 * DECIMAL_SCALE // 10, "int8", -1),
        (-128 * DECIMAL_SCALE, "int8", -128),
        (2555 * DECIMAL_SCALE // 10, "uint256", 255),
        # Out of bounds before truncation
        (-2, "uint8", None),
        (-2, "uint256", None),
        (2555 * DECIMAL_SCALE // 10, "uint8", None),
        (-1285 * DECIMAL_SCALE // 10, "int8", None),
    ],
)
def test_decimal_to_integer(raw: int, target: str, expected: int | None) -> None:
    if expected is None:
        with pytest.raises(Revert):
            vyper_convert(raw, DECIMAL_T, _t(target))
    else:
        assert vyper_convert(raw, DECIMAL_T, _t(target)) == expected


@pytest.mark.parametrize(
    ("value", "source", "expected"),
    [
        (b"\xce", "bytes1", -50),
        (bytes.fromhex("0ee8c700"), "bytes4", 0x0EE8C700),
        (BYTES20, "bytes20", int.from_bytes(BYTES20, "big") - (1 << 160)),
        ((0x3CE9 << 96).to_bytes(32, "big"), "bytes32", 0x3CE9 << 96),
        (BytesValue(b"\x3a"), "bytes", 0x3A),
        (BytesValue(b"\xff"), "bytes", -1),
    ],
)
def test_bytes_to_decimal_is_raw(value: Value, source: str, expected: int) -> None:
    assert vyper_convert(value, _t(source), DECIMAL_T) == expected


def test_bytes32_to_decimal_out_of_range_reverts() -> None:
    with pytest.raises(Revert):
        vyper_convert(b"\x7f" + b"\0" * 31, _t("bytes32"), DECIMAL_T)


@pytest.mark.parametrize(
    ("value", "source", "target", "expected"),
    [
        (b"\xff" * 32, "bytes32", "int128", -1),
        (b"\x80" + b"\0" * 31, "bytes32", "int128", None),
        (BytesValue(b"\xff"), "bytes", "int8", -1),
        (BytesValue(b"\x80\x00"), "bytes", "int128", -32768),
        (BytesValue(b"\xff"), "bytes", "uint8", 255),
        (BytesValue(b""), "bytes", "int8", 0),
    ],
)
def test_bytes_to_signed_integer_sign_extends(
    value: Value, source: str, target: str, expected: int | None
) -> None:
    if expected is None:
        with pytest.raises(Revert):
            vyper_convert(value, _t(source), _t(target))
    else:
        assert vyper_convert(value, _t(source), _t(target)) == expected


def test_narrowing_fixed_bytes() -> None:
    assert vyper_convert(bytes.fromhex("04000000"), _t("bytes4"), _t("bytes1")) == b"\x04"
    with pytest.raises(Revert):
        vyper_convert(bytes.fromhex("04000001"), _t("bytes4"), _t("bytes1"))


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
