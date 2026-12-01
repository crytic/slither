# pragma version ^0.4.0

xs: DynArray[uint256, 5]
touched: public(uint256)

@deploy
def __init__():
    self.xs = [10, 20, 30]

@internal
def touch(x: uint256) -> bool:
    self.touched += 1
    return x % 2 == 0

@external
@view
def guarded(i: uint256) -> bool:
    return i < len(self.xs) and self.xs[i] == 20

@external
@view
def either(i: uint256) -> bool:
    return i >= len(self.xs) or self.xs[i] > 15

@external
def side_effect(x: uint256) -> bool:
    return x > 5 and self.touch(x)

@external
@pure
def checked_rhs(a: uint8) -> bool:
    return a > 200 or a + 100 > 150
