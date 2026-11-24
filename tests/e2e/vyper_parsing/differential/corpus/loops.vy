# pragma version ^0.4.0

@external
@pure
def bounded(n: uint256) -> uint256:
    total: uint256 = 0
    for i: uint256 in range(n, bound=10):
        total += i
    return total

@external
@pure
def constant_range() -> uint256:
    total: uint256 = 0
    for i: uint256 in range(3, 9):
        total = total * 10 + i
    return total

@external
@pure
def start_end(start: uint8, n: uint8) -> uint256:
    total: uint256 = 0
    s: uint256 = convert(start, uint256)
    for i: uint256 in range(s, s + convert(n, uint256), bound=6):
        total = total * 7 + i
    return total

@external
@pure
def break_continue(n: uint256) -> uint256:
    total: uint256 = 0
    for i: uint256 in range(20):
        if i == n:
            break
        if i % 3 == 0:
            continue
        total += i
    return total

@external
@pure
def nested(n: uint8) -> uint256:
    total: uint256 = 0
    for i: uint256 in range(5):
        for j: uint256 in range(5):
            if j > i:
                break
            total += i * j + convert(n, uint256)
    return total

@external
@pure
def iterate(xs: DynArray[uint256, 6]) -> uint256:
    total: uint256 = 0
    for x: uint256 in xs:
        total = total * 3 + x % 1000
    return total

@external
@pure
def iterate_static(xs: uint8[3]) -> uint256:
    total: uint256 = 0
    for x: uint8 in xs:
        total = total * 300 + convert(x, uint256)
    return total

@external
@pure
def iterate_literal(a: uint256) -> uint256:
    total: uint256 = 0
    for x: uint256 in [1, 2, 3]:
        total += x * (a % 100)
    return total

@external
@pure
def early_return(n: uint256) -> uint256:
    for i: uint256 in range(10):
        if i * i > n:
            return i
    return 99
