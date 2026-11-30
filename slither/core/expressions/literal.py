from typing import TYPE_CHECKING, Any

from slither.core.expressions.expression import Expression
from slither.core.solidity_types.elementary_type import Fixed, Int, Ufixed, Uint
from slither.utils.arithmetic import convert_subdenomination
from slither.utils.integer_conversion import convert_string_to_int

if TYPE_CHECKING:
    from slither.core.solidity_types.type import Type

# Frozenset of numeric type strings for O(1) lookup (avoids list concatenation on each check)
_NUMERIC_TYPES: frozenset[str] = frozenset(Int + Uint + Fixed + Ufixed + ["address"])


# The escape sequences of a string literal for the characters that cannot be written as is
_ESCAPES = str.maketrans({"\\": "\\\\", '"': '\\"', "\n": "\\n", "\r": "\\r", "\t": "\\t"})


class Literal(Expression):
    def __init__(
        self,
        value: int | str | bytes,
        custom_type: "Type | str",
        subdenomination: str | None = None,
        hex_written: bool = False,
    ) -> None:
        """hex_written: value is "0x" followed by the bytes of the literal (a literal that is
        not valid UTF-8, which solc only gives in hex)"""
        super().__init__()
        self._value = value
        self._hex_written = hex_written
        self._type = custom_type
        self._subdenomination = subdenomination

        # Cache converted int string for numeric types (avoids expensive re-conversion in __str__)
        # Only cache when custom_type is a string to preserve original __str__ behavior:
        # ElementaryType inputs bypass conversion (self.type in list fails for objects)
        self._cached_str: str | None = None
        if (
            (subdenomination is None or subdenomination == "")
            and isinstance(custom_type, str)
            and custom_type in _NUMERIC_TYPES
            and not isinstance(value, bytes)
        ):
            self._cached_str = str(convert_string_to_int(value))

    @property
    def value(self) -> int | str | bytes:
        return self._value

    @property
    def converted_value(self) -> int | str | bytes:
        """Return the value of the literal, accounting for subdenomination e.g. ether"""
        subdenomination = self.subdenomination
        if subdenomination is not None and subdenomination != "":
            return convert_subdenomination(str(self._value), subdenomination)
        return self._value

    @property
    def hex_written(self) -> bool:
        return self._hex_written

    @property
    def type(self) -> "Type | str":
        return self._type

    @property
    def subdenomination(self) -> str | None:
        return self._subdenomination

    def __str__(self) -> str:
        if self.subdenomination is not None and self.subdenomination != "":
            return str(self.converted_value)

        if self._cached_str is not None:
            return self._cached_str

        value = self._value
        if isinstance(value, bytes):
            return "0x" + value.hex()
        if str(self._type) != "string" or not isinstance(value, str):
            # bool and address literals
            return str(value)
        if self._hex_written:
            return f'hex"{value[2:]}"'
        return '"' + value.translate(_ESCAPES) + '"'

    def __eq__(self, other: Any) -> bool:
        if not isinstance(other, Literal):
            return False
        return (self.value, self.subdenomination) == (other.value, other.subdenomination)
