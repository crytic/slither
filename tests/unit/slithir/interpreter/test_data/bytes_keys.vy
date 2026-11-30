# Mappings keyed by Bytes literals (Vyper's functional tests, test_bytes_map_keys): the access
# paths name the key as the hex string of the literal.
foo: HashMap[Bytes[10], uint256]


@deploy
def __init__():
    self.foo[b"hello"] = 3


@external
def set(k: Bytes[10], v: uint256):
    self.foo[k] = v


@external
def get() -> uint256:
    return self.foo[b"hello"]
