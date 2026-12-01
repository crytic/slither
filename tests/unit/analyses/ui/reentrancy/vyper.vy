#@ vyper: 0.4.3
#@ exhaustive: stale
# Reentrancy in Vyper: @nonreentrant is a compiler lock the analysis knows. The lock is
# shared by guarded functions only, so withdraw can still be reentered. Paths are rooted
# at the module, named after the file.
# pragma version 0.4.3

balances: HashMap[address, uint256]


@external
def withdraw():
    amount: uint256 = self.balances[msg.sender]
    raw_call(msg.sender, b"", value=amount)  #~ stale: vyper.balances[msg.sender] by withdraw, deposit
    self.balances[msg.sender] = 0


@external
@nonreentrant
def guarded_withdraw():
    amount: uint256 = self.balances[msg.sender]
    raw_call(msg.sender, b"", value=amount)  #~ !stale: vyper.balances[msg.sender] by guarded_withdraw
    #~| stale: vyper.balances[msg.sender] by withdraw
    self.balances[msg.sender] = 0


@external
@payable
def deposit():
    self.balances[msg.sender] += msg.value
