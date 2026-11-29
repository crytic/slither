# pragma version >=0.5.0b1
# Since Vyper 0.5, an interface writes the default of an argument as `...` (the callee knows
# its value): the frontend crashed on it (Vyper test test_external_contract_calls.py)
interface Foo:
    def foo(arg1: uint256 = ...) -> uint256: nonpayable

@external
def foo(arg1: uint256 = 7) -> uint256:
    return arg1 + 1

@external
def call_default() -> uint256:
    return extcall Foo(self).foo()

@external
def call_explicit(x: uint256) -> uint256:
    return extcall Foo(self).foo(x % 100)
