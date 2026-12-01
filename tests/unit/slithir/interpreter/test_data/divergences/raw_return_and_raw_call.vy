# pragma version ^0.4.0
# @raw_return returns the Bytes value as the return data, without ABI encoding; raw_call used as
# a value returns at most max_outsize bytes and reverts on failure (it returned its success
# flag) (Vyper test features/decorators/test_raw_return.py)
interface Self:
    def empty() -> Bytes[1]: nonpayable

@external
@raw_return
def echo(x: Bytes[100]) -> Bytes[100]:
    return x

@raw_return
@external
def empty() -> Bytes[1]:
    return b""

@external
def call_with_decode() -> Bytes[1]:
    return extcall Self(self).empty()

@external
def call_raw(x: Bytes[100]) -> Bytes[4]:
    return raw_call(self, abi_encode(x, method_id=method_id("echo(bytes)")), max_outsize=4)

@external
def call_missing() -> Bytes[4]:
    return raw_call(self, method_id("missing()"), max_outsize=4)
