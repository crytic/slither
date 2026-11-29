import itertools
import math
from typing import Any

from slither.core.solidity_types.type import Type


# see https://solidity.readthedocs.io/en/v0.4.24/miscellaneous.html?highlight=grammar
from slither.exceptions import SlitherException

Int = [
    "int",
    "int8",
    "int16",
    "int24",
    "int32",
    "int40",
    "int48",
    "int56",
    "int64",
    "int72",
    "int80",
    "int88",
    "int96",
    "int104",
    "int112",
    "int120",
    "int128",
    "int136",
    "int144",
    "int152",
    "int160",
    "int168",
    "int176",
    "int184",
    "int192",
    "int200",
    "int208",
    "int216",
    "int224",
    "int232",
    "int240",
    "int248",
    "int256",
]

Max_Int: dict[str, int] = {
    k: 2 ** (8 * i - 1) - 1 if i > 0 else 2**255 - 1 for i, k in enumerate(Int)
}
Min_Int: dict[str, int] = {
    k: -(2 ** (8 * i - 1)) if i > 0 else -(2**255) for i, k in enumerate(Int)
}

Uint = [
    "uint",
    "uint8",
    "uint16",
    "uint24",
    "uint32",
    "uint40",
    "uint48",
    "uint56",
    "uint64",
    "uint72",
    "uint80",
    "uint88",
    "uint96",
    "uint104",
    "uint112",
    "uint120",
    "uint128",
    "uint136",
    "uint144",
    "uint152",
    "uint160",
    "uint168",
    "uint176",
    "uint184",
    "uint192",
    "uint200",
    "uint208",
    "uint216",
    "uint224",
    "uint232",
    "uint240",
    "uint248",
    "uint256",
]

Max_Uint: dict[str, int] = {
    k: 2 ** (8 * i) - 1 if i > 0 else 2**256 - 1 for i, k in enumerate(Uint)
}
Min_Uint: dict[str, int] = dict.fromkeys(Uint, 0)


Byte = [
    "byte",
    "bytes",
    "bytes1",
    "bytes2",
    "bytes3",
    "bytes4",
    "bytes5",
    "bytes6",
    "bytes7",
    "bytes8",
    "bytes9",
    "bytes10",
    "bytes11",
    "bytes12",
    "bytes13",
    "bytes14",
    "bytes15",
    "bytes16",
    "bytes17",
    "bytes18",
    "bytes19",
    "bytes20",
    "bytes21",
    "bytes22",
    "bytes23",
    "bytes24",
    "bytes25",
    "bytes26",
    "bytes27",
    "bytes28",
    "bytes29",
    "bytes30",
    "bytes31",
    "bytes32",
]

Max_Byte: dict[str, int | None] = {k: 2 ** (8 * (i + 1)) - 1 for i, k in enumerate(Byte[2:])}
Max_Byte["bytes"] = None
Max_Byte["string"] = None
Max_Byte["byte"] = 255
Min_Byte: dict[str, int] = dict.fromkeys(Byte, 0)
Min_Byte["bytes"] = 0x0
Min_Byte["string"] = 0x0
Min_Byte["byte"] = 0x0

# bytes and string have no max value (None)
MaxValues: dict[str, int | None] = {**Max_Int, **Max_Uint, **Max_Byte}
MinValues: dict[str, int] = {**Min_Int, **Min_Uint, **Min_Byte}

# https://solidity.readthedocs.io/en/v0.4.24/types.html#fixed-point-numbers
M = list(range(8, 257, 8))
N = list(range(0, 81))
MN = list(itertools.product(M, N))

Fixed = [f"fixed{m}x{n}" for (m, n) in MN] + ["fixed"]
Ufixed = [f"ufixed{m}x{n}" for (m, n) in MN] + ["ufixed"]

ElementaryTypeName = ["address", "bool", "string", "var"] + Int + Uint + Byte + Fixed + Ufixed


class NonElementaryType(Exception):
    pass


class ElementaryType(Type):
    """
    A value type, or Solidity's ``bytes`` and ``string``.

    ``max_length`` is the bound N of Vyper's ``Bytes[N]`` and ``String[N]`` (None in Solidity):
    a longer value reverts where Vyper checks it. The bound does not take part in equality:
    Vyper converts a value to a type with a larger bound implicitly.
    """

    def __init__(self, t: str, max_length: int | None = None) -> None:
        if t not in ElementaryTypeName:
            raise NonElementaryType
        if max_length is not None and t not in ("bytes", "string"):
            raise SlitherException(f"Only bytes and string have a maximum length, not {t}")
        super().__init__()
        self._max_length = max_length
        if t == "uint":
            t = "uint256"
        elif t == "int":
            t = "int256"
        elif t == "byte":
            t = "bytes1"
        self._type = t

    @property
    def is_dynamic(self) -> bool:
        return self._type in ("bytes", "string")

    @property
    def type(self) -> str:
        return self._type

    @property
    def max_length(self) -> int | None:
        return self._max_length

    @property
    def name(self) -> str:
        return self.type

    @property
    def size(self) -> int:
        """
            Return the size in bits
            Raise SlitherException if the type has no size
        Returns:
            int
        """
        t = self._type
        if t.startswith("uint"):
            return int(t[len("uint") :])
        if t.startswith("int"):
            return int(t[len("int") :])
        if t == "bool":
            return 8
        if t == "address":
            return 160
        if t.startswith("bytes") and t != "bytes":
            return int(t[len("bytes") :]) * 8
        raise SlitherException(f"{t} does not have a size")

    @property
    def storage_size(self) -> tuple[int, bool]:
        if self._type in ["string", "bytes"]:
            if self._max_length is not None:
                # Vyper stores the length followed by the data, in place
                return 32 + math.ceil(self._max_length / 32) * 32, True
            return 32, True
        return int(self.size / 8), False

    @property
    def min(self) -> int:
        if self.name in MinValues:
            return MinValues[self.name]
        raise SlitherException(f"{self.name} does not have a min value")

    @property
    def max(self) -> int | None:
        """
        None for bytes and string
        """
        if self.name in MaxValues:
            return MaxValues[self.name]
        raise SlitherException(f"{self.name} does not have a max value")

    def __str__(self) -> str:
        return self._type

    def __eq__(self, other: Any) -> bool:
        # Use type() and direct _type access for performance (41M calls in typical analysis)
        if type(other) is not ElementaryType:
            return False
        return self._type == other._type

    def __hash__(self) -> int:
        return hash(self._type)
