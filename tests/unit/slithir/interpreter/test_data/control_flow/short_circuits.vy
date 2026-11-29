# pragma version ~=0.4.0
# `and`, `or` and `x if c else y` in every context. `n` counts the evaluations of the operands
# with side effects; `10 // x` reverts when x is 0: the right operand of `and` and `or`, and the
# branch of a conditional that is not taken, must neither run nor revert.

n: public(uint256)
items: public(DynArray[uint256, 4])


@deploy
def __init__():
    self.items.append(1)


@internal
def hit(x: uint256) -> bool:
    self.n += 1
    return x % 2 == 0


@internal
def count(x: uint256) -> uint256:
    self.n += 1
    return x


@external
def assignment(a: bool, x: uint256) -> (bool, uint256):
    r: bool = a and 10 // x > 1
    r = r or self.hit(x)
    return r, self.n


@external
def return_value(a: bool, x: uint256) -> bool:
    return a or (self.hit(x) and 10 // x > 2)


@external
def assertion(a: bool, x: uint256) -> uint256:
    assert a or 10 // x > 0, "asserted"
    return self.n


@external
def if_condition(a: bool, x: uint256) -> uint256:
    if a and 10 // x > 1:
        return 1
    elif not a or self.hit(x):
        return 2
    return 3


@external
def ternary(a: bool, x: uint256) -> uint256:
    y: uint256 = self.count(x) if a else 10 // x
    return y + (self.count(1) if x > 3 else self.n)


@external
def nested(a: bool, b: bool, x: uint256) -> bool:
    return (a and self.hit(x)) or (self.hit(x + 1) if b else 10 // x > 0)


@external
def in_arguments(a: bool, x: uint256) -> bytes32:
    return keccak256(abi_encode(self.count(x) if a else 0, x > 2 and self.hit(x), self.n))


@external
def in_index(a: bool, x: uint256) -> uint256:
    return self.items[0 if a and self.hit(x) else 0]


@external
def loop(x: uint256) -> uint256:
    total: uint256 = 0
    for i: uint256 in range(4):
        if i > 1 and self.hit(x + i):
            continue
        total += i if x > 1 or self.hit(i) else 1
    return total


@external
def operands_before(a: bool, x: uint256) -> uint256:
    return self.n + (self.count(x) if a else self.n) + self.n
