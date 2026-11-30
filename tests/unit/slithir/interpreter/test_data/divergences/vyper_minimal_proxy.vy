# pragma version ^0.4.0
# create_minimal_proxy_to was not interpreted (Vyper tests test_create_functions.py): the proxy
# runs this contract's code on its own storage
counter: public(uint256)
last: public(address)

@external
@payable
def proxy(salted: bool, amount: uint256) -> uint256:
    target: address = empty(address)
    if salted:
        target = create_minimal_proxy_to(self, value=min(amount, self.balance), salt=keccak256("s"))
    else:
        target = create_minimal_proxy_to(self)
    self.last = target
    return target.balance + target.codesize

@external
def bump() -> uint256:
    self.counter += 1
    return self.counter

@external
def bump_last() -> uint256:
    return extcall Bumper(self.last).bump()

interface Bumper:
    def bump() -> uint256: nonpayable

@external
def same() -> bool:
    return create_minimal_proxy_to(self) == self
