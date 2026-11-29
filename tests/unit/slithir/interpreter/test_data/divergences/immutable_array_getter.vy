# pragma version ^0.4.0
# The getter of a public immutable or constant array takes an index, like the getter of a
# storage array (Vyper test storage_variables/test_getters.py)
e: public(immutable(uint256[2]))
f: public(constant(uint256[2])) = [3, 7]

@deploy
def __init__():
    e = [2, 3]
