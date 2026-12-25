ALLOWED: constant(uint256[2]) = [1, 2]
stored: uint256[2]

@external
def in_storage(x: uint256) -> bool:
    return x in self.stored

@external
def in_local(x: uint256) -> bool:
    local: uint256[2] = [1, 2]
    return x not in local

@external
def in_constant(x: uint256) -> bool:
    return x in ALLOWED
