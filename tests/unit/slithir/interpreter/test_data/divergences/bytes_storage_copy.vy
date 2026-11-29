# pragma version ^0.4.0
# Vyper copies Bytes into storage by whole words: the last data word keeps the bytes that
# followed the data in the source (here, what `a` left in the buffer of `x`), and a source
# bounded by 32 bytes always writes one data word, even when it is empty (Vyper test
# features/test_state_variable_widening.py)
s: Bytes[256]
t: Bytes[100]

@external
def via_memory(a: Bytes[256], b: Bytes[256]):
    x: Bytes[256] = a
    x = b
    self.s = x

@external
def set_long(x: Bytes[100]):
    self.t = x

@external
def clear_short():
    e: Bytes[10] = b""
    self.t = e
