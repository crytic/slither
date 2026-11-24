# pragma version ^0.4.0

@external
def get_D(_xp: uint256[3], _amp: uint256):
    S: uint256 = 0
    for x: uint256 in _xp:
        S += x
