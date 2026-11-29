# pragma version ^0.4.0
# Vyper evaluates the value of `rows[i].append(value)` before the array when they may overlap:
# `rows[1].append(rows.pop()[0])` checks the index 1 after the pop and reverts (Vyper test
# types/test_array_indexing.py)
rows: DynArray[DynArray[uint256, 3], 3]

@external
def local_rows(index: uint256) -> DynArray[DynArray[uint256, 3], 3]:
    rows: DynArray[DynArray[uint256, 3], 3] = [[1], [2]]
    rows[index % 2].append(rows.pop()[0])
    return rows

@external
def storage_rows() -> DynArray[DynArray[uint256, 3], 3]:
    self.rows = [[1], [2]]
    self.rows[1].append(self.shrink())
    return self.rows

@internal
def shrink() -> uint256:
    self.rows.pop()
    return 5
