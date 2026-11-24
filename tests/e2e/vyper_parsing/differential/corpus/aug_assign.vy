# pragma version ^0.4.0

# Augmented assignments evaluate their target before their value

trace: public(uint256)
m: public(HashMap[uint256, uint256])
arr: public(uint256[4])

@internal
def index(x: uint256) -> uint256:
    self.trace = self.trace * 10 + 1
    return x % 4

@internal
def amount(x: uint256) -> uint256:
    self.trace = self.trace * 10 + 2
    return x % 7

@external
def add_to_map(x: uint256):
    self.trace = 0
    self.m[self.index(x)] += self.amount(x)

@external
def add_to_array(x: uint256):
    self.trace = 0
    self.arr[self.index(x)] += self.amount(x)

@external
def assign(x: uint256):
    self.trace = 0
    self.m[self.index(x)] = self.amount(x)
