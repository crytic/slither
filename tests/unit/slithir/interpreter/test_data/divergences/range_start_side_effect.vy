# pragma version ^0.4.0
# The start of `range(start, end, bound=N)` was evaluated again by the bound checks: a start
# with a side effect ran twice (Vyper test features/iteration/test_for_range.py)
@external
def foo() -> (uint256, DynArray[uint256, 3]):
    x: DynArray[uint256, 3] = [3, 1]
    res: DynArray[uint256, 3] = empty(DynArray[uint256, 3])
    for i: uint256 in range(x.pop(), x.pop(), bound=3):
        res.append(i)
    return len(x), res
