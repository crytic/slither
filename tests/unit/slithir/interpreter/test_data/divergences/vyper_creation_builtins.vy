# pragma version ^0.4.0
# raw_create and create_copy_of were not interpreted, and their value= and salt= were dropped
# by the frontend (Vyper tests test_create_functions.py)
counter: public(uint256)
last: public(address)

@external
@payable
def copy_self(amount: uint256) -> uint256:
    target: address = create_copy_of(self, value=min(amount, self.balance))
    self.last = target
    return target.balance

@external
def bump() -> uint256:
    self.counter += 1
    return self.counter
