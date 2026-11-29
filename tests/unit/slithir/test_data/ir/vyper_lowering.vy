# Lowering of Vyper 0.4 constructs to SlithIR

interface Test:
    def foo() -> (int128, uint256): nonpayable

interface Pool:
    def price(i: uint256 = 0) -> uint256: view

flag Role:
    A
    B
    C

counter: uint256
xs: DynArray[uint256, 4]
items: DynArray[uint256, 3]
s: int128
n: uint256


# Flag members are powers of two
@external
@view
def flag_member() -> Role:
    return Role.C


# Half-open range, the end evaluated once before the loop, with its bound checks
@external
@pure
def range_loop(m: uint256) -> uint256:
    total: uint256 = 0
    for i: uint256 in range(2, m, bound=5):
        total += i
    return total


# raise and return have no successor
@external
def terminators(a: uint256) -> uint256:
    if a == 0:
        raise "zero"
    if a == 1:
        return 1
    return 2


# raw_call checks its success unless revert_on_failure=False, which returns the flag
@external
def raw_calls(target: address) -> Bytes[32]:
    raw_call(target, b"")
    ok: bool = raw_call(target, b"", revert_on_failure=False)
    return raw_call(target, b"", max_outsize=32, value=1) if ok else b""


# send reverts on failure, like transfer
@external
def send_value(to: address):
    send(to, 1)


# pop returns the element and leaves it in storage
@external
def pop_element() -> uint256:
    return self.xs.pop()


# append reads the length before growing the array
@external
def append_length():
    self.xs.append(len(self.xs))


# The index access only runs when the bound check passed; operands that cannot revert
# stay a binary operation
@external
@view
def guarded_index(i: uint256) -> bool:
    return i < len(self.xs) and self.xs[i] == 1


@external
@view
def plain_and(a: bool, b: bool) -> bool:
    return a and b


# One function per ABI signature of an interface function with default arguments
@external
@view
def default_arguments(pool: Pool) -> uint256:
    return staticcall pool.price() + staticcall pool.price(1)


# Literals take the type of the other operand; block.prevrandao is a bytes32
@external
@view
def typed_literals(a: int8) -> (int8, bytes32):
    return a - 100, block.prevrandao


# A short-circuit condition is evaluated into a variable, then tested
@external
@pure
def conditions(a: uint256, b: uint256) -> uint256:
    if a > 2 and b // a > 1:
        return 1
    return 0


# Membership short-circuits: the elements after the deciding one are not evaluated
@internal
def fa() -> uint256:
    return 1


@internal
def fb() -> uint256:
    raise


@external
def membership_calls(x: uint256) -> bool:
    return x not in [self.fa(), self.fb()]


@external
def membership_literals(x: uint256) -> bool:
    return x in [1, 2, 3]


# The value tested for membership is evaluated once
@internal
def h() -> uint256:
    self.n += 1
    return self.n


@external
def membership_value_once() -> bool:
    return self.h() in [1, 2, 3]


# A ternary on a split short-circuit condition keeps its two branches
@external
def ternary_on_short_circuit(c: bool, x: uint256) -> int128:
    v: int128 = (self.s // self.s) if (c and (x in self.items)) else self.s
    return v


# Tuple results of internal calls and of calls through an interface conversion
@internal
def foo() -> (int128, int128):
    return 2, 3


@external
def interface_conversion():
    a: int128 = 0
    b: int128 = 0
    (a, b) = self.foo()
    x: address = 0x0000000000000000000000000000000000000000
    c: uint256 = 0
    a, c = extcall Test(x).foo()


# The parameter of an internal function merges the arguments of its callers
@internal
def set_counter(y: uint256):
    self.counter = y


@external
def internal_callers(x: uint256):
    self.set_counter(x)
    self.set_counter(1)


# Default arguments of internal calls are passed explicitly
@internal
def with_default(y: uint256, config: bool = True):
    self.counter = y


@external
def default_argument_given(x: uint256):
    self.with_default(x, False)
    self.with_default(1, False)


@external
def default_argument_omitted(x: uint256):
    self.with_default(x)
    self.with_default(1)
