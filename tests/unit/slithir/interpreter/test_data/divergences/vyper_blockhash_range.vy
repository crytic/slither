# pragma version ^0.4.0
# Vyper's blockhash reverts on a block that is not one of the 256 before the current one, where
# Solidity's returns 0; the interpreter gave it Solidity's semantics (Vyper test
# environment_variables/test_blockhash.py)
@external
def at(offset: uint256) -> bytes32:
    return blockhash(block.number + offset % 4 - 2)
