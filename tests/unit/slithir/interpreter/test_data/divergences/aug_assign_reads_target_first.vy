# pragma version ^0.4.0
# Vyper reads the target of `x += f()` before the call, which here writes x (found by the
# Vyper fuzzer, seed 225)
x: public(int256)
total: public(uint256)

@internal
def reset() -> int256:
    self.x = 1
    return 2

@internal
def bump() -> uint256:
    self.total += 10
    return 1

@external
def f() -> int256:
    self.x += self.reset()
    return self.x

@external
def g(n: uint256) -> uint256:
    self.total = n % 100
    self.total *= self.bump()
    return self.total
