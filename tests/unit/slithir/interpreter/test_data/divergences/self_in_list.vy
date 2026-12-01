# pragma version >=0.5.0b1
# Vyper 0.5 types `self` in `[self]` as the contract itself when the list is the argument of
# an unbounded interface parameter: the frontend did not convert that type (Vyper test
# features/test_ternary.py)
interface Sink:
    def sink(input: DynArray[address, ...]) -> DynArray[address, 3]: nonpayable

@external
def sink(input: DynArray[address, 3]) -> DynArray[address, 3]:
    return input

@external
def do_it(other: address, b: bool) -> DynArray[address, 3]:
    return extcall Sink(self).sink([self] if b else [other])
