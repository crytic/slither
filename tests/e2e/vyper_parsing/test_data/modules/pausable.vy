# pragma version ^0.4.0

import ownable

uses: ownable

paused: public(bool)

@internal
def pause():
    ownable.check_owner()
    self.paused = True

@internal
def check_not_paused():
    assert not self.paused, "paused"
