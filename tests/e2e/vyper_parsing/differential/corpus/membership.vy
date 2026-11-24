# pragma version ^0.4.0

# Membership tests whose sides have side effects: each side is evaluated once

counter: public(uint256)
fixed: uint256[3]
dynamic: DynArray[uint256, 3]

@deploy
def __init__():
    self.fixed = [1, 2, 6]
    self.dynamic = [1, 2, 6]

@internal
def bump(x: uint256) -> uint256:
    self.counter += x % 3 + 1
    return self.counter

@external
def in_fixed(x: uint256) -> bool:
    return self.bump(x) in self.fixed

@external
def not_in_dynamic(x: uint256) -> bool:
    return self.bump(x) not in self.dynamic

@external
@view
def in_literal(x: uint256) -> bool:
    return x in [self.counter, 2]
