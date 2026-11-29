# pragma version >=0.5.0b1
# Variables holding tuples: a tuple literal builds the structure that holds them, a returned or
# unpacked tuple variable gives its components, and an unpacking assignment assigned nothing
# (Vyper tests features/test_ternary.py and features/test_tuple_widening.py)
x: (uint256, Bytes[64])

@external
def set(n: uint256, s: Bytes[64]):
    u: (uint256, Bytes[64]) = (n, s)
    self.x = u

@external
def get() -> (uint256, Bytes[64]):
    return self.x

@external
def pick(c: bool, n: uint256, s: Bytes[64]) -> (uint256, Bytes[64]):
    u: (uint256, Bytes[64]) = (n, s)
    v: (uint256, Bytes[64]) = (n // 2, b"")
    return u if c else v

@external
def unpack(a: Bytes[10], n: uint256, s: String[5]) -> (uint256, String[64], Bytes[40], uint256):
    x: ((Bytes[10], uint256), String[5], uint256) = ((a, n), s, n // 2)
    inner: (Bytes[40], uint256) = (b"", 0)
    t: String[64] = ""
    m: uint256 = 0
    inner, t, m = x
    return inner[1], t, inner[0], m
