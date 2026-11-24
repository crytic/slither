from functools import total_ordering

from slither.core.solidity_types.elementary_type import ElementaryType, Int, Uint
from slither.slithir.variables.variable import SlithIRVariable
from slither.utils.arithmetic import convert_subdenomination
from slither.utils.integer_conversion import convert_string_to_int


@total_ordering
class Constant(SlithIRVariable):
    def __init__(
        self,
        val: str,
        constant_type: ElementaryType | None = None,
        subdenomination: str | None = None,
        original_value: str | None = None,
    ) -> None:
        """`original_value` is the source text when it is not `val` (e.g. a folded expression)."""
        super().__init__()
        assert isinstance(val, str)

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
