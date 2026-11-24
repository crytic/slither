# pragma version ^0.4.0

lock: transient(bool)
OWNER: public(immutable(address))
LIMIT: constant(uint256) = 100
counter: uint256

@deploy
@payable
def __init__():
    OWNER = msg.sender

@external
def bump(x: uint256) -> uint256:
    assert not self.lock
    self.lock = True
    self.counter += x
    self.counter **= 2
    assert self.counter <= LIMIT, UNREACHABLE
    self.lock = False
    if x == 0:
        raise UNREACHABLE
    return self.counter

@external
def stop():
    assert msg.sender == OWNER
    selfdestruct(OWNER)
