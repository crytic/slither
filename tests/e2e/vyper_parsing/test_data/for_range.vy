# pragma version ^0.4.0

@external
def ranges(start: uint256, n: uint256) -> uint256:
    total: uint256 = 0
    for i: uint256 in range(3, 7):
        total += i
    for j: uint256 in range(n, bound=8):
        total += j
    for k: uint256 in range(start, start + n, bound=8):
        total += k
    for v: uint256 in [1, 2, 3]:
        total += v
    return total
