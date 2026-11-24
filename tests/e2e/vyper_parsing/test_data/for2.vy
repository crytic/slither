# pragma version ^0.4.0

x: constant(uint256) = 1 + 1
MAX_QUEUE: constant(uint256) = 1 + x

interface IStrategy:
    def asset() -> address: view
    def maxWithdraw(owner: address) -> uint256: view

@external
def for_loop(strategies: DynArray[address, MAX_QUEUE]):
    _strategies: DynArray[address, MAX_QUEUE] = strategies

    for i: uint256 in range(10):
        max_withdraw: uint256 = staticcall IStrategy(_strategies[i]).maxWithdraw(self)
