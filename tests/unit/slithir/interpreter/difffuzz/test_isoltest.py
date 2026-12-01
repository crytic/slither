"""The parser of solc's semantic test format (isoltest expectations)."""

from pathlib import Path

import pytest
from eth_utils.crypto import keccak

from slither.slithir.interpreter.difffuzz.isoltest import (
    CallKind,
    FormatError,
    parse_event,
    parse_file,
)


def word(value: int) -> bytes:
    return (value % (1 << 256)).to_bytes(32, "big")


def parse(tmp_path: Path, text: str):
    path = tmp_path / "test.sol"
    path.write_text(text)
    return parse_file(path)


def test_sources_settings_and_calls(tmp_path: Path) -> None:
    test = parse(
        tmp_path,
        "==== Source: a.sol ====\ncontract A {}\n==== Source: b.sol ====\n"
        'import "a.sol";\ncontract B {}\n'
        "// ====\n// compileViaYul: true\n// EVMVersion: >=shanghai\n// ----\n"
        "// f(uint256,(bool,bytes)[2]): 1, -1 -> 2\n// gas legacy: 123\n// gas ir code: 7\n",
    )
    assert list(test.sources) == ["a.sol", "b.sol"]
    assert test.main == "b.sol"
    assert test.settings == {"compileViaYul": "true", "EVMVersion": ">=shanghai"}
    [call] = test.calls
    assert call.kind is CallKind.CALL
    assert call.signature == "f(uint256,(bool,bytes)[2])"
    assert call.arguments == word(1) + word(-1)
    assert call.output == word(2)


def test_literals(tmp_path: Path) -> None:
    test = parse(
        tmp_path,
        "contract C {}\n// ----\n"
        '// f(): left(0x4200ef), right(true), "ab\\x01\\n", hex"00ff", 0x0102, left(1) -> false\n',
    )
    [call] = test.calls
    expected = (
        bytes.fromhex("4200ef") + bytes(29),
        word(1),
        b"ab\x01\n" + bytes(28),
        b"\x00\xff",
        word(0x0102),
        b"\x01" + bytes(31),
    )
    assert call.arguments == b"".join(expected)
    assert call.output == word(0)


def test_failure_value_and_multiline(tmp_path: Path) -> None:
    test = parse(
        tmp_path,
        "contract C {}\n// ----\n"
        "// constructor(), 2 wei: 3 ->\n"
        '// g(), 1 ether -> FAILURE, hex"4e487b71", 0x11\n'
        "// h(uint256):\n// 1\n// -> 2 # a comment #\n"
        '// (): hex"aabb" -> \n'
        "// i() # no arrow #\n",
    )
    constructor, g, h, low_level, i = test.calls
    assert constructor.kind is CallKind.CONSTRUCTOR
    assert (constructor.value, constructor.arguments) == (2, word(3))
    assert g.failure and g.value == 10**18
    assert g.output == bytes.fromhex("4e487b71") + word(0x11)
    assert (h.arguments, h.output) == (word(1), word(2))
    assert low_level.kind is CallKind.LOW_LEVEL and low_level.arguments == b"\xaa\xbb"
    assert not i.failure and i.output == b""


def test_library_and_builtins(tmp_path: Path) -> None:
    test = parse(
        tmp_path,
        'contract C {}\n// ----\n// library: L\n// library: "a.sol":M\n'
        "// account: 1 -> 0x1212\n// balance -> 0\n// storageEmpty -> 1\n",
    )
    l, m, account, balance, empty = test.calls
    assert (l.kind, l.signature) == (CallKind.LIBRARY, "L")
    assert (m.signature, m.library_file) == ("M", "a.sol")
    assert account.kind is CallKind.BUILTIN and account.argument_texts == ["1"]
    assert balance.signature == "balance" and empty.output == word(1)


def test_events(tmp_path: Path) -> None:
    test = parse(
        tmp_path,
        "contract C {}\n// ----\n// f() ->\n"
        '// ~ emit E(uint256,string): #0x01, 0x40, 3, "abc"\n'
        "// ~ emit <anonymous>: #0x2a\n"
        "// ~ emit F() from 0x137aa4dfc0911524504fcd4d98501f179bc13b4a\n",
    )
    first, anonymous, other = test.calls[0].events
    assert first.signature == "E(uint256,string)"
    assert first.topics == (word(1),)
    assert first.data == word(0x40) + word(3) + b"abc" + bytes(29)
    assert anonymous.signature is None and anonymous.topics == (word(42),)
    assert other.emitter == 0x137AA4DFC0911524504FCD4D98501F179BC13B4A
    assert keccak(text=other.signature or "") == keccak(text="F()")


@pytest.mark.parametrize(
    "expectations",
    ["// f(): 1.5 -> 1\n", '// f(): left("a") -> 1\n', "// gas ir: 1\n", "// f( -> 1\n"],
    ids=["fixed-point", "aligned-string", "gas-first", "bad-signature"],
)
def test_format_errors(tmp_path: Path, expectations: str) -> None:
    with pytest.raises(FormatError):
        parse(tmp_path, "contract C {}\n// ----\n" + expectations)


def test_event_value_list_needs_commas() -> None:
    with pytest.raises(FormatError):
        parse_event("E(uint256): 1 2", 1)
