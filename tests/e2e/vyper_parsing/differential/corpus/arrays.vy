# pragma version ^0.4.0

items: public(DynArray[uint256, 3])
fixed: public(uint256[4])
last_popped: public(uint256)

@external
def push(x: uint256):
    self.items.append(x)

@external
def pop_item() -> uint256:
    v: uint256 = self.items.pop()
    self.last_popped = v
    return v

@external
@view
def get(i: uint256) -> uint256:
    return self.items[i]

@external
def set_fixed(i: uint256, v: uint256):
    self.fixed[i] = v

@external
@view
def length() -> uint256:
    return len(self.items)

@external
@view
def contains(x: uint256) -> bool:
    return x in self.items

@external
@pure
def in_list(x: uint256) -> bool:
    return x in [1, 5, 9]

@external
@pure
def local_array(n: uint8) -> uint256:
    xs: DynArray[uint256, 4] = []
    for i: uint256 in range(convert(n, uint256), bound=6):
        xs.append(i)
    return len(xs)
