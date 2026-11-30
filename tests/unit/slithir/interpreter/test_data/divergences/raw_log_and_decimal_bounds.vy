# pragma version ^0.4.0
# raw_log and max_value/min_value of decimal were not interpreted (Vyper tests test_logging.py
# and test_constants.py)
x: bytes32

@external
def logs(data: Bytes[40]):
    raw_log([], b"moo")
    self.x = 0x1111111111111111111111111111111111111111111111111111111111111111
    raw_log([self.x, keccak256(data)], data)

@external
@pure
def bounds(a: decimal) -> (bool, bool, decimal):
    return a == max_value(decimal), a == min_value(decimal), max_value(decimal)
