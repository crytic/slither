# pragma version ^0.4.0
# String and Bytes values were compared by identity, so `x == ","` was false (Vyper test
# features/iteration/test_for_in_list.py)
@external
def a() -> bool:
    xs: DynArray[String[33], 3] = ["hello", ",", "world"]
    return xs[1] == ","

@external
def b() -> bool:
    x: String[33] = ","
    return x == ","

@external
def c() -> uint256:
    xs: DynArray[String[33], 3] = ["hello", ",", "world"]
    return len(xs[1])

@external
def d(s: String[8], b: Bytes[4]) -> (bool, bool):
    return s == "abc", b != b"\x01"
