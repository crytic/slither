# pragma version ^0.4.0

LIMIT: constant(uint256) = 50
owner: public(address)
counter: public(uint256)

@deploy
def __init__():
    self.owner = msg.sender

@internal
@pure
def scaled(x: uint256, factor: uint256 = LIMIT) -> uint256:
    return x * factor

@internal
@view
def caller_is_owner() -> bool:
    return msg.sender == self.owner

@external
@pure
def defaults(x: uint256) -> (uint256, uint256):
    return self.scaled(x), self.scaled(x, 3)

@external
@view
def internal_sender() -> bool:
    return self.caller_is_owner()

@external
@pure
def ternary(a: int128) -> int128:
    return a if a > 0 else -a

@external
@pure
def branches(a: uint256) -> uint256:
    if a < 10:
        return 1
    elif a < 100:
        return 2
    else:
        if a == 1000:
            raise "thousand"
        return 3

@external
def bump(x: uint256) -> uint256:
    self.counter += x
    assert self.counter <= LIMIT, "over the limit"
    return self.counter

@external
@pure
def checks(a: uint256) -> uint256:
    assert a != 7
    assert a != 8, UNREACHABLE
    if a == 9:
        raise
    return a
