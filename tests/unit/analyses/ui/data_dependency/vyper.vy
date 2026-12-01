#@ vyper: 0.4.3
#@ exhaustive: depends
# Data dependency in Vyper: state through self, HashMaps, internal calls and structs.
# As in Solidity, mapping keys and loop bounds are not data dependencies.
# pragma version 0.4.3

struct Point:
    x: uint256
    y: uint256

total: public(uint256)
balances: HashMap[address, uint256]
point: Point


@internal
def _double(x: uint256) -> uint256:
    return x * 2


@external
@payable
def deposit():
    self.balances[msg.sender] += msg.value  #~ depends: balances <- msg.value
    #~| !depends: balances <- msg.sender
    self.total = self.total + msg.value  #~ depends: total <- msg.value


@external
def run(a: uint256, b: uint256) -> uint256:
    r: uint256 = self._double(a)  #~ depends: r <- a
    return r


@external
def fields(a: uint256, b: uint256) -> uint256:
    self.point.x = a
    self.point.y = b
    r: uint256 = self.point.y  #~ depends: r <- b, point
    #~| !depends: r <- a
    return r


@external
def loop(n: uint256) -> uint256:
    acc: uint256 = 0
    for i: uint256 in range(n, bound=10):
        acc += i  #~ depends: acc <- i
        #~| !depends: acc <- n
    return acc
