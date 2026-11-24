# pragma version ^0.4.0

from ethereum.ercs import IERC20
import ownable
import pausable
import fixedpoint
from . import IVault

initializes: ownable
initializes: pausable[ownable := ownable]

exports: ownable.transfer_ownership
exports: (pausable.paused, ownable.owner)

token: public(IERC20)
vault: IVault
total: uint256

@deploy
def __init__(token: IERC20, vault: IVault):
    ownable.__init__()
    self.token = token
    self.vault = vault

@external
def pause():
    pausable.pause()

@external
def deposit(amount: uint256) -> uint256:
    pausable.check_not_paused()
    assert extcall self.token.transferFrom(msg.sender, self, amount, default_return_value=True)
    shares: uint256 = extcall self.vault.deposit(fixedpoint.scale(amount))
    position: IVault.Position = staticcall self.vault.position(self)
    self.total += position.amount
    return shares
