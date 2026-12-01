# pragma version ^0.4.0

struct X:
    y: int8
    z: address

@external
def test() -> X:
    return X(y=1, z=msg.sender)
