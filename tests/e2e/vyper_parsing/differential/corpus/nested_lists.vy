# pragma version ^0.4.0

# Empty lists nested in list literals

grid: DynArray[DynArray[uint256, 3], 3]

@deploy
def __init__():
    self.grid = [[], [1, 2], []]

@external
def lengths(v: uint256) -> uint256:
    rows: DynArray[DynArray[uint256, 2], 2] = [[], [v, v + 1]]
    return len(rows[0]) * 10 + len(rows[1]) + len(self.grid[v % 3])
