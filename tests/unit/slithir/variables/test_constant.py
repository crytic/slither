"""SlithIR constants."""

from slither.core.solidity_types import ElementaryType
from slither.slithir.variables import Constant


def test_bytes_value() -> None:
    assert Constant("0xabcd", ElementaryType("bytes2")).bytes_value() == b"\xab\xcd"
    # A string literal: too short to be the hex of a bytes4
    assert Constant("0x12", ElementaryType("bytes4")).bytes_value() is None
    assert Constant("0x12", ElementaryType("bytes")).bytes_value() is None
    hex_literal = Constant("0xff00", ElementaryType("bytes"), original_value='hex"ff00"')
    assert hex_literal.bytes_value() == b"\xff\x00"
    assert Constant("1", ElementaryType("uint256")).bytes_value() is None
