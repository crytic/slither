# pragma version ^0.4.0
# A struct constant was analyzed before its struct had fields: it was built without its values
# (Vyper test calling_convention/test_external_contract_calls.py)
struct X:
    x: int128
    y: address

BAR: constant(X) = X(x=1, y=0x0000000000000000000000000000000000012345)

@external
def out_literals() -> X:
    return BAR
