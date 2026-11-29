# pragma version ^0.4.0
# A Bytes default argument was read as an integer (its hex text) by the interpreter's own
# literal reader (Vyper test calling_convention/test_default_parameters.py)
@external
def foo(a: uint256, c: Bytes[100] = b"testing", d: uint256 = 999) -> (Bytes[100], uint256):
    return c, d + a % 7
