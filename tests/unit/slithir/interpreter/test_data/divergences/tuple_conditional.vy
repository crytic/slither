# pragma version ~=0.4.3

# A conditional of tuples is a tuple of its components, not a static array of one value
# (Vyper test features/test_ternary.py::test_ternary_tuple)
s: uint256


@external
def swap(t: bool, x: uint256, y: uint256) -> (uint256, uint256):
    return (x, y) if t else (y, x)


@external
def mixed(t: bool, x: uint256, y: uint8) -> (uint256, uint8):
    self.s = x
    return (self.s, y) if t else (x + 1, y // 2)
