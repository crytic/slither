from fractions import Fraction

from slither.exceptions import SlitherError


def convert_string_to_fraction(val: str | bytes | int) -> Fraction:
    if isinstance(val, bytes):
        return Fraction(int.from_bytes(val, byteorder="big"))
    if isinstance(val, int):
        return Fraction(val)
    if val.startswith(("0x", "0X")):
        return Fraction(int(val, 16))

    # Fractions do not support underscore separators (on Python <3.11)
    val = val.replace("_", "")

    if "e" in val or "E" in val:
        base, expo = val.split("e") if "e" in val else val.split("E")
        base, expo = Fraction(base), int(expo)
        # solc computes literal expressions on rationals of at most 4096 bits, so a literal
        # needs not fit in 256 bits, as 1e100 in `(-1) ** 1e100`; 10**1233 is the largest
        # power of ten in 4096 bits.
        # See https://github.com/ethereum/solidity/blob/9e61f92bd4d19b430cb8cb26f1c7cf79f1dff380/libsolidity/ast/Types.cpp#L1281-L1290
        if expo > 1233:
            if base != Fraction(0):
                raise SlitherError(
                    f"{base}e{expo} is too large to fit in any Solidity integer size"
                )
            return Fraction(0)
        return Fraction(base) * Fraction(10**expo)

    return Fraction(val)


def convert_string_to_int(val: str | int) -> int:
    return int(convert_string_to_fraction(val))
