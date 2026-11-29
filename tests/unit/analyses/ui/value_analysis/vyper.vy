#@ vyper: 0.4.3
# Value analysis in Vyper: assert refines, constants flow through internal calls.
# pragma version 0.4.3


@internal
@pure
def _add1(x: uint256) -> uint256:
    return x + 1


@external
@pure
def constants() -> uint256:
    a: uint256 = self._add1(1)
    return a  #~ value: a == 2


@external
@pure
def asserted(x: uint256) -> uint256:
    assert x != 0
    assert x < 10
    return x  #~ value: x in [1, 9]
