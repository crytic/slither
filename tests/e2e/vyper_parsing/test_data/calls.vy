# pragma version ^0.4.0

interface Pool:
    def price(i: uint256 = 0) -> uint256: view
    def swap(a: uint256, b: int128) -> (uint256, bool): nonpayable
    def fund(): payable

pool: Pool

@external
@payable
def external_calls(a: uint256) -> uint256:
    p: uint256 = staticcall self.pool.price()
    q: uint256 = staticcall self.pool.price(a)
    x: uint256 = 0
    ok: bool = False
    x, ok = extcall self.pool.swap(a, 3)
    extcall self.pool.fund(value=msg.value, gas=50000)
    return p + q + x

@external
def low_level(target: address, data: Bytes[100]) -> Bytes[32]:
    raw_call(target, data)
    out: Bytes[32] = raw_call(target, data, max_outsize=32, value=1)
    success: bool = raw_call(target, data, revert_on_failure=False)
    response: Bytes[32] = b""
    success, response = raw_call(target, data, max_outsize=32, revert_on_failure=False)
    if not success:
        raw_revert(response)
    send(target, 1)
    out = raw_call(target, data, max_outsize=32, is_delegate_call=True)
    return out

@external
def builtins(a: uint256, s: int128, data: Bytes[100]) -> uint256:
    m: uint256 = min(a, 5) + max(a, 5) + pow_mod256(a, 3) + isqrt(a) + len(data)
    h: bytes32 = keccak256(data)
    w: uint256 = as_wei_value(a, "gwei")
    c: Bytes[132] = abi_encode(a, s, method_id=method_id("foo(uint256,int128)"))
    y: uint256 = abi_decode(slice(data, 0, 32), uint256)
    t: (uint256, address) = abi_decode(data, (uint256, address))
    mx: uint256 = max_value(uint256) - convert(min_value(uint8), uint256)
    small: uint8 = convert(a, uint8)
    neg: int256 = -convert(s, int256)
    u: uint256 = unsafe_add(a, 1) + unsafe_sub(a, 1) + unsafe_mul(a, 2) + unsafe_div(a, 2)
    am: uint256 = uint256_addmod(a, 1, 7) + uint256_mulmod(a, 1, 7)
    bits: uint256 = (a << 2) >> 1 | a & 3 ^ 4
    inv: uint256 = ~a
    e: Bytes[100] = empty(Bytes[100])
    code: bool = msg.sender.is_contract
    size: uint256 = msg.sender.codesize
    bal: uint256 = msg.sender.balance
    hsh: bytes32 = msg.sender.codehash
    z: int128 = s if a > 2 else -s
    return m + w + y + mx + u + am + bits + inv + convert(small, uint256)
