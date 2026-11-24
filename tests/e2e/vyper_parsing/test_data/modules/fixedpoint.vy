# pragma version ^0.4.0

SCALE: constant(uint256) = 10 ** 18

@internal
@pure
def mul_div(a: uint256, b: uint256, d: uint256) -> uint256:
    return a * b // d

@internal
@pure
def scale(a: uint256) -> uint256:
    return self.mul_div(a, SCALE, 1)
