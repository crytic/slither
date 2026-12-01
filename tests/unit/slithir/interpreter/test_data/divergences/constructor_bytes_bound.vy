# pragma version ^0.4.0
# A Bytes[3] constructor argument longer than 3 bytes must revert the deployment (Vyper test
# features/test_clampers.py)
foo: Bytes[3]

@deploy
def __init__(x: Bytes[3]):
    self.foo = x

@external
def get_foo() -> Bytes[3]:
    return self.foo
