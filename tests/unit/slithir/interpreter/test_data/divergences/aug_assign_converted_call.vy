# pragma version ^0.4.0
# Vyper reads the target of `x += convert(f(), T)` before the call, which here writes x: a
# conversion hid the call from the lowering's check for state changes
x: public(uint256)

@internal
def reset() -> uint8:
    self.x = 1
    return 2

@external
def f(n: uint256) -> uint256:
    self.x = n % 100
    self.x += convert(self.reset(), uint256)
    return self.x
