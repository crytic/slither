# pragma version ^0.4.0

import counter_module

initializes: counter_module

exports: counter_module.count

totals: public(HashMap[address, uint256])
last: public(uint256)

@deploy
def __init__():
    counter_module.__init__()

@external
def bump() -> uint256:
    self.last = counter_module.increment()
    return self.last

@external
def bump_by(x: uint8) -> uint256:
    self.last = counter_module.increment(convert(x, uint256))
    return self.last

@external
def record(x: uint256) -> uint256:
    self.totals[msg.sender] += x
    return self.totals[msg.sender]

@external
@view
def is_sender() -> bool:
    return counter_module.sender_is(msg.sender)
