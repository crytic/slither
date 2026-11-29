# pragma version ^0.4.0
# `self.inner()[0]` indexes the tuple a call returns (the interpreter could not index it), and
# a Bytes key read from storage is hashed like any Bytes key (Vyper tests types/test_lists.py
# and features/test_bytes_map_keys.py)
struct Foo:
    one: Bytes[5]
    two: Bytes[100]

a: HashMap[Bytes[100], int128]
b: Foo

@deploy
def __init__():
    self.a[b"hello"] = 1069
    self.a[b"potato"] = 31337
    self.b = Foo(one=b"hello", two=b"potato")

@internal
def inner() -> (int128, int128):
    return 1, 2

@external
def outer() -> int128[2]:
    return [333, self.inner()[1]]

@external
def get_two() -> int128:
    return self.a[self.b.two]
