# pragma version ^0.4.0
# skip_contract_check and default_return_value were dropped: Vyper checks that the callee has
# code before a call that returns nothing, unless skip_contract_check, and a call that returns
# no data has its default_return_value (Vyper test test_external_contract_calls.py)
interface Token:
    def transfer(to: address, amount: uint256) -> bool: nonpayable
    def poke(): nonpayable

EMPTY: constant(address) = 0x1234567890AbcdEF1234567890aBcdef12345678

@external
def transfer(to: address, amount: uint256):
    pass

@external
def poke_skipped():
    extcall Token(EMPTY).poke(skip_contract_check=True)

@external
def poke_checked():
    extcall Token(EMPTY).poke()

@external
def default_checked() -> bool:
    return extcall Token(EMPTY).transfer(self, 1, default_return_value=True)

@external
def default_skipped() -> bool:
    return extcall Token(EMPTY).transfer(self, 1, default_return_value=True, skip_contract_check=True)

@external
def default_of_self() -> bool:
    return extcall Token(self).transfer(self, 1, default_return_value=False)
