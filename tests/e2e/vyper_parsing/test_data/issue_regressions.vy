# pragma version 0.4.3
# Vyper programs of issues fixed by the overhaul

struct Triple:
    values: uint256[3]

total: uint256
A: immutable(uint256[3])
C: constant(uint256[3]) = [4, 5, 6]


@deploy
def __init__():
    A = [1, 2, 3]


# crytic/slither#2195: loops over an immutable and over a constant array
@external
@view
def iterate_immutable_and_constant() -> uint256:
    s: uint256 = 0
    for i: uint256 in A:
        s += i
    for j: uint256 in C:
        s += j
    return s


# crytic/slither#2194: a loop over the array member of a struct
@external
@pure
def iterate_struct_member() -> uint256:
    x: Triple = Triple(values=[1, 2, 3])
    s: uint256 = 0
    for i: uint256 in x.values:
        s += i
    return s


# crytic/slither#2193: raw_call to a constant address
@external
def call_empty_address():
    raw_call(empty(address), b"")


# crytic/slither#2192: a statement after `pass` is part of the body
@internal
def store(a: uint256):
    pass
    self.total = a


@external
def call_store():
    self.store(2)
