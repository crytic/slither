# pragma version ^0.4.0

flag Role:
    ADMIN
    MINTER
    BURNER

struct Pair:
    first: uint256
    second: int128

roles: public(HashMap[address, Role])
pairs: HashMap[uint256, Pair]

@external
def grant(minter: bool, burner: bool):
    r: Role = Role.ADMIN
    if minter:
        r = r | Role.MINTER
    if burner:
        r = r | Role.BURNER
    self.roles[msg.sender] = r

@external
@view
def is_minter() -> bool:
    return Role.MINTER in self.roles[msg.sender]

@external
@view
def is_not_burner() -> bool:
    return Role.BURNER not in self.roles[msg.sender]

@external
@view
def flag_value(minter: bool) -> Role:
    if minter:
        return Role.MINTER | Role.BURNER
    return Role.BURNER

@external
def store(k: uint256, a: uint256, b: int128):
    self.pairs[k] = Pair(first=a, second=b)

@external
@view
def load(k: uint256) -> (uint256, int128):
    p: Pair = self.pairs[k]
    return p.first, p.second

@external
def copy_semantics(k: uint256) -> uint256:
    p: Pair = self.pairs[k]
    p.first = 7
    self.pairs[k].second = -1
    return self.pairs[k].first + p.first

@external
@pure
def to_unsigned(x: int128) -> uint256:
    return convert(x, uint256)

@internal
@pure
def _split(a: uint256) -> (uint256, uint256):
    return a // 10, a % 10

@external
@pure
def tuples(a: uint256) -> uint256:
    x: uint256 = 0
    y: uint256 = 0
    x, y = self._split(a)
    t: (uint256, uint256) = self._split(x)
    return y * 100 + t[0] + t[1]
