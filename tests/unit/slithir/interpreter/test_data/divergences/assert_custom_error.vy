# pragma version >=0.5.0b1
# `assert test, E(...)` raised the custom error whatever the test, and built it before the
# test: Vyper builds it only when the test fails (Vyper test features/test_custom_errors.py)
error Unauthorized:
    caller: address

error ShouldNotEvaluate:
    value: uint256

@external
def check(x: uint256):
    assert x > 0, Unauthorized(caller=msg.sender)

@external
def lazy(x: uint256):
    assert x == 0 or x > 5, ShouldNotEvaluate(value=1 // (x % 3))
