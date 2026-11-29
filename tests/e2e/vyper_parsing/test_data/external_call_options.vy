interface Token:
    def transfer(to: address, amount: uint256) -> bool: nonpayable
    def poke(): nonpayable

@external
def pay(token: Token, to: address):
    extcall token.poke(skip_contract_check=True)
    assert extcall token.transfer(to, 1, default_return_value=True)
