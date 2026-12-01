# pragma version ^0.4.0
# Vyper evaluates operands left to right and reads a variable when it evaluates it: the first
# component of `return self.my_array, self.my_array.pop()` is the array before the pop (Vyper
# test types/test_dynamic_array.py)
my_array: DynArray[uint256, 5]
counter: uint256

@internal
def bump() -> uint256:
    self.counter += 1
    return self.counter

@external
def foo(xs: DynArray[uint256, 5]) -> (DynArray[uint256, 5], uint256):
    for x: uint256 in xs:
        self.my_array.append(x)
    return self.my_array, self.my_array.pop()

@external
def bar() -> (uint256, uint256, uint256):
    return self.counter, self.bump(), self.counter
