# pragma version >=0.5.0b1
# An immutable read before its assignment holds the zero value: the interpreter made a new one
# at each read, which the SSA form saw as a missing definition (Vyper test
# features/test_immutable.py)
arr: public(immutable(DynArray[uint256, 2]))
n: public(uint256)

@deploy
def __init__(k: uint256):
    self.n = len(self.arr)
    if k % 2 == 1:
        x: uint256 = self.arr[0]
    self.arr = [k]
