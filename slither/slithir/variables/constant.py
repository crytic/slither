import re
from functools import total_ordering

from Crypto.Hash import keccak

from slither.core.solidity_types.elementary_type import ElementaryType, Int, Uint
from slither.slithir.variables.variable import SlithIRVariable
from slither.utils.arithmetic import convert_subdenomination
from slither.utils.integer_conversion import convert_string_to_int


def fixed_bytes_size(constant_type: ElementaryType | None) -> int | None:
    """N for bytesN, None for any other type."""
    if constant_type is None:
        return None
    name = constant_type.name
    if name.startswith("bytes") and name[5:].isdecimal():
        return int(name[5:])
    return None


def _is_hex(value: str, digits: int) -> bool:
    if not value.startswith("0x") or len(value) != 2 + digits:
        return False
    return all(c in "0123456789abcdefABCDEF" for c in value[2:])


# The origin of a folded hash: keccak256 of a string literal, of a hex literal, or of either
# converted to bytes or string (see slither.visitors.slithir.expression_to_slithir._fold_hash)
_HASH_ORIGIN = re.compile(
    r"keccak256\((?:(?P<conversion>bytes|string)\((?P<inner>.*)\)|(?P<literal>.*))\)", re.DOTALL
)
_STRING_LITERAL = re.compile(r'"((?:[^"\\]|\\.)*)"', re.DOTALL)
_HEX_LITERAL = re.compile(r'hex"([0-9a-fA-F]*)"')
_UNESCAPED = {"n": "\n", "r": "\r", "t": "\t"}


def _unescaped(text: str) -> str:
    """The text of a string literal as Slither prints it (see Literal.__str__)"""
    return re.sub(r"\\(.)", lambda m: _UNESCAPED.get(m[1], m[1]), text, flags=re.DOTALL)


def _literal_constant(literal: str, literal_type: str) -> "tuple[Constant, bytes] | None":
    """The constant a string or hex literal written as Slither prints it is, and its bytes"""
    hex_literal = _HEX_LITERAL.fullmatch(literal)
    if hex_literal is not None:
        data = bytes.fromhex(hex_literal[1])
        constant = Constant("0x" + data.hex(), ElementaryType(literal_type), None, literal)
        return constant, data
    string_literal = _STRING_LITERAL.fullmatch(literal)
    if string_literal is None:
        return None
    text = _unescaped(string_literal[1])
    return Constant(text, ElementaryType(literal_type)), text.encode("utf8")


@total_ordering
class Constant(SlithIRVariable):
    __slots__ = ("_index", "_original_value", "_subdenomination", "_val")

    def __init__(
        self,
        val: str,
        constant_type: ElementaryType | None = None,
        subdenomination: str | None = None,
        original_value: str | None = None,
    ) -> None:
        """`original_value` is the source text when it is not `val` (e.g. a folded expression)."""
        super().__init__()
        self._index = 0
        assert isinstance(val, str)
        # A bytesN constant given as a number (e.g. a selector) is stored in hex, like the hex
        # literals of the source. A dynamic bytes constant written in hex (a literal that is not
        # UTF-8, creation code) has the original value 'hex"..."'.
        size = fixed_bytes_size(constant_type)
        if size is not None and val.isdecimal():
            val = "0x" + int(val).to_bytes(size, "big").hex()

        self._original_value = val if original_value is None else original_value
        self._subdenomination = subdenomination

        if subdenomination is not None and subdenomination != "":
            val = str(convert_subdenomination(val, subdenomination))

        if constant_type:
            assert isinstance(constant_type, ElementaryType)
            self._type = constant_type
            if constant_type.type in Int + Uint + ["address"]:
                self._val: bool | int | str = convert_string_to_int(val)
            elif constant_type.type == "bool":
                self._val = (val == "true") | (val == "True")
            else:
                self._val = val
        else:
            if val.isdigit():
                self._type = ElementaryType("uint256")
                self._val = convert_string_to_int(val)
            else:
                self._type = ElementaryType("string")
                self._val = val

        self._name = str(self._val)

    def convert_to_fixed_bytes(self, constant_type: ElementaryType) -> None:
        """Give a number constant converted to a bytesN, as in `bytes32 b = 0`, that type"""
        size = fixed_bytes_size(constant_type)
        value = self._val
        assert size is not None and isinstance(value, int) and not isinstance(value, bool)
        self._type = constant_type
        self._val = "0x" + value.to_bytes(size, "big").hex()
        self._name = self._val

    @property
    def value(self) -> bool | int | str:
        """
        Return the value.
        If the expression was an hexadecimal delcared as hex'...'
        return a str
        Returns:
            (str | int | bool)
        """
        return self._val

    def bytes_value(self) -> bytes | None:
        """The bytes of a constant written in hex (bytesN, or a hex literal), None otherwise."""
        value = self._val
        if not isinstance(value, str) or not isinstance(self._type, ElementaryType):
            return None
        size = fixed_bytes_size(self._type)
        if size is not None and _is_hex(value, 2 * size):
            return bytes.fromhex(value[2:])
        if self._type.name in ("bytes", "string") and self._original_value.startswith('hex"'):
            return bytes.fromhex(value[2:])
        return None

    def converted_to_fixed_bytes(self, size: int) -> bytes | None:
        """The value of `bytesN(c)` for N = size: the first bytes of a string (UTF-8) or of a
        hex literal, or the bytes of a number. None for a bool."""
        value = self._val
        raw = self.bytes_value()
        if raw is None and isinstance(value, str):
            raw = value.encode("utf8")
        if raw is not None:
            return raw[:size].ljust(size, b"\0")
        if isinstance(value, int) and not isinstance(value, bool):
            return (value % (1 << (8 * size))).to_bytes(size, "big")
        return None

    @property
    def hash_preimage(self) -> "Constant | None":
        """The literal whose keccak256 this constant is, when it was folded from
        `keccak256("..")` (crytic/slither#1512): `"something":string` for
        `0x..:bytes32 orig("keccak256(\\"something\\")")`. None for other constants."""
        if self._type != ElementaryType("bytes32"):
            return None
        origin = _HASH_ORIGIN.fullmatch(self._original_value)
        if origin is None:
            return None
        conversion = origin["conversion"]
        literal = origin["literal"] if conversion is None else origin["inner"]
        preimage = _literal_constant(literal, conversion or "string")
        if (
            preimage is None
            or "0x" + keccak.new(digest_bits=256, data=preimage[1]).hexdigest() != self._val
        ):
            return None
        return preimage[0]

    @property
    def subdenomination(self) -> str | None:
        """The unit of the literal (ether, days, ...), or None"""
        return self._subdenomination

    @property
    def original_value(self) -> str:
        """
        Return the string representation of the value
        :return: str
        """
        return self._original_value

    def __str__(self) -> str:
        return str(self.value)

    def __eq__(self, other: object) -> bool:
        return self.value == other

    def __ne__(self, other: object) -> bool:
        return self.value != other

    def __lt__(self, other: object) -> bool:
        if isinstance(other, Constant):
            other_value = other.value
        elif isinstance(other, str):
            other_value = other
        else:
            raise NotImplementedError
        value = self.value
        if isinstance(value, str) and isinstance(other_value, str):
            return value < other_value
        # bool is a subclass of int
        if isinstance(value, int) and isinstance(other_value, int):
            return value < other_value
        raise TypeError(f"'<' not supported between {value!r} and {other_value!r}")

    def __repr__(self) -> str:
        return f"{self.value!s}"

    def __hash__(self) -> int:
        return self._val.__hash__()
