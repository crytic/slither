# pragma version ^0.4.0

@external
@pure
def add8(a: uint8, b: uint8) -> uint8:
    return a + b

@external
@pure
def sub8(a: uint8, b: uint8) -> uint8:
    return a - b

@external
@pure
def mul128(a: int128, b: int128) -> int128:
    return a * b

@external
@pure
def div_mod(a: int128, b: int128) -> (int128, int128):
    return a // b, a % b

@external
@pure
def udiv(a: uint256, b: uint256) -> uint256:
    return a // b + a % (b | 1)

@external
@pure
def powers(a: uint256) -> (uint256, uint256):
    return a ** 3, 3 ** (a % 200)

@external
@pure
def negate(a: int256) -> int256:
    return -a

@external
@pure
def shifts(a: uint256, b: uint8) -> (uint256, uint256):
    return a << convert(b, uint256), a >> convert(b, uint256)

@external
@pure
def bits(a: uint256, b: uint256) -> uint256:
    return (a & b) | (a ^ b) | ~a

@external
@pure
def unsafe(a: uint8, b: uint8) -> (uint8, uint8, uint8):
    return unsafe_add(a, b), unsafe_sub(a, b), unsafe_mul(a, b)

@external
@pure
def narrow(a: uint256) -> uint8:
    return convert(a, uint8)

@external
@pure
def to_unsigned(a: int256) -> uint256:
    return convert(a, uint256)

@external
@pure
def to_int8(a: int128) -> int8:
    return convert(a, int8)

@external
@pure
def literal_types(a: int8) -> int8:
    return a * 2 - 100

@external
@pure
def builtins(a: uint256, b: uint256) -> (uint256, uint256, uint256, uint256):
    return min(a, b), max(a, b), uint256_addmod(a, b, 7), isqrt(a)

@external
@pure
def compound(a: uint256, b: uint256) -> uint256:
    x: uint256 = a
    x += b
    x -= b // 2
    x *= 3
    x //= (b | 1)
    x %= 1000
    return x
