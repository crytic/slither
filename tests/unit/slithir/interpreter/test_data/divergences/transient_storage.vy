# pragma version ^0.4.0
# pragma evm-version cancun
# Transient variables (Vyper test test_transient.py) were not interpreted: they are in the
# transient storage, cleared after each transaction
x: transient(uint256)
counts: transient(HashMap[address, uint256])
y: public(uint256)

@external
def bump(v: uint256) -> uint256:
    self.x += v
    self.counts[msg.sender] += 1
    self.y = self.x
    return self.counts[msg.sender]

@external
def twice(v: uint256) -> uint256:
    self.x = v
    self.x += v
    return self.x

@external
@view
def read() -> uint256:
    return self.x
