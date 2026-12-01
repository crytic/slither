# pragma version ^0.4.0

count: public(uint256)
STEP: constant(uint256) = 3

@deploy
def __init__():
    self.count = 1

@internal
def increment(by: uint256 = STEP) -> uint256:
    self.count += by
    return self.count

@internal
@view
def sender_is(user: address) -> bool:
    return msg.sender == user
