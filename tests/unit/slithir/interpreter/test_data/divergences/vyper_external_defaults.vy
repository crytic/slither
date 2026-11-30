# pragma version ^0.4.0
# The default arguments of external functions were evaluated only for literals, constants and
# environment variables (Vyper tests test_default_parameters.py): expressions, tuples and
# structs now run as IR, left to right
struct Bar:
    a: address
    b: int128

BASE: constant(uint256) = 5
counter: public(uint256)

@external
def tuple_default(x: uint256, y: (uint256, bool) = (BASE + 1, True)) -> uint256:
    a: uint256 = y[0]
    b: bool = y[1]
    return x + a if b else x

@external
def struct_default(x: int128, s: Bar = Bar(a=msg.sender, b=-10)) -> (address, int128):
    return s.a, s.b + x

@external
def expression_default(x: uint256, y: uint256 = BASE ** 2 + block.number % 3) -> uint256:
    self.counter += 1
    return x + y
