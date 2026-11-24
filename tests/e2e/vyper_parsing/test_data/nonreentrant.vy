# pragma version ^0.4.0

interface Callback:
    def callback(): nonpayable

balances: HashMap[address, uint256]

@external
@nonreentrant
def withdraw():
    amount: uint256 = self.balances[msg.sender]
    extcall Callback(msg.sender).callback()
    self.balances[msg.sender] = 0

@external
@view
@nonreentrant
def balance_of(user: address) -> uint256:
    return self.balances[user]

@external
def deposit():
    self.balances[msg.sender] += 1

@internal
@nonreentrant
def _locked():
    pass

@external
def call_locked():
    self._locked()
