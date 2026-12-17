@internal
def bitwise(a: uint256, b: uint256) -> uint256:
    c: uint256 = a ^ b
    c ^= ~a
    return c

@internal
def div_assign(a: uint256, b: uint256) -> uint256:
    c: uint256 = a
    c /= b
    return c
