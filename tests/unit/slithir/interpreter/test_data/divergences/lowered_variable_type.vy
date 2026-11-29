# pragma version >=0.4.0
# A conditional's value, computed into a variable by nodes added after the statement reading it,
# was untyped when the statement's IR was generated: `-t` became `0:uint256 - t`, so int256 min
# reverted (differential fuzzer, Vyper seed 280)
r: public(int256)


@external
def f(a: int256, c: bool):
    self.r = (a - (-(a if c else a)))
