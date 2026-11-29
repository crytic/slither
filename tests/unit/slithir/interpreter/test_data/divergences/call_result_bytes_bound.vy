# pragma version ^0.4.0
# Vyper checks the values an external call returns like calldata: a Bytes[3] result longer
# than 3 bytes reverts
interface Short:
    def data(n: uint256) -> Bytes[3]: view

@external
@view
def data(n: uint256) -> Bytes[10]:
    return slice(b"0123456789", 0, n % 11)

@external
@view
def short_data(n: uint256) -> Bytes[3]:
    return staticcall Short(self).data(n)
