# pragma version ^0.4.0

owner: public(address)

event OwnershipTransferred:
    previous_owner: indexed(address)
    new_owner: indexed(address)

@deploy
def __init__():
    self.owner = msg.sender

@internal
def check_owner():
    assert msg.sender == self.owner, "ownable: caller is not the owner"

@external
def transfer_ownership(new_owner: address):
    self.check_owner()
    self._transfer_ownership(new_owner)

@internal
def _transfer_ownership(new_owner: address):
    old_owner: address = self.owner
    self.owner = new_owner
    log OwnershipTransferred(previous_owner=old_owner, new_owner=new_owner)
