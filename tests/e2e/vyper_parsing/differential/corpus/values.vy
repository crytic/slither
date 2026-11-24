# pragma version ^0.4.0

counts: public(uint256[4])
calls: public(uint256)

@internal
@pure
def _overwrite(xs: DynArray[uint256, 3]) -> uint256:
    xs[0] = 99
    return xs[0]

@external
@pure
def by_value(a: uint256) -> (uint256, uint256):
    xs: DynArray[uint256, 3] = [a, a, a]
    changed: uint256 = self._overwrite(xs)
    return changed, xs[0]

@internal
def _next() -> uint256:
    self.calls += 1
    return self.calls % 4

@external
def aug_index(x: uint256) -> uint256:
    self.counts[self._next()] += x
    return self.counts[self.calls % 4]

@external
@pure
def signed_shift(a: int256, b: uint8) -> int256:
    return a >> convert(b, uint256)

@external
@pure
def absolute(a: int256) -> int256:
    return abs(a)

@external
@pure
def signed_pow(a: int128) -> int128:
    return a ** 3

@external
@pure
def bool_convert(a: bool, b: uint8) -> (uint256, bool):
    return convert(a, uint256), convert(b, bool)

@external
@pure
def nested_ternary(a: uint256) -> uint256:
    return 1 if a < 10 else (2 if a < 100 else 3)
