# pragma version >=0.5.0b1
# Since Vyper 0.5, interfaces may leave bounds open (`DynArray[T, ...]`, `Bytes[...]`): the
# frontend crashed on them, and Vyper checks at runtime that a value fits the bound of the
# variable that receives it (Vyper test features/test_inf_dynarray_runtime.py)
interface Source:
    def items(n: uint256) -> DynArray[uint256, ...]: view
    def text(n: uint256) -> Bytes[...]: view

@external
@view
def items(n: uint256) -> DynArray[uint256, 10]:
    out: DynArray[uint256, 10] = []
    for i: uint256 in range(10):
        if i < n % 11:
            out.append(i)
    return out

@external
@view
def text(n: uint256) -> Bytes[10]:
    return slice(b"0123456789", 0, n % 11)

@external
@view
def few_items(n: uint256) -> DynArray[uint256, 4]:
    return staticcall Source(self).items(n)

@external
@view
def short_text(n: uint256) -> Bytes[3]:
    x: Bytes[3] = staticcall Source(self).text(n)
    return x
