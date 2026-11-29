"""Vyper semantics of the SlithIR interpreter, checked by hand and against the compiled bytecode.

Vyper does not pack storage, keeps the popped element of a DynArray in storage, copies values on
assignment, represents flags as bit masks, fills default arguments of external functions, takes
a single reentrancy lock and reverts without data on failed checks.
"""

from collections.abc import Sequence
from pathlib import Path

import pytest
from eth_abi.abi import decode, encode
from eth_utils.crypto import keccak

from slither import Slither
from slither.slithir.interpreter import Interpreter, TxResult
from slither.slithir.interpreter.difffuzz.fuzz import run_file
from slither.slithir.interpreter.difffuzz.harness import DifferentialRun, contract_bytecode
from slither.slithir.interpreter.errors import error_string_data
from slither.slithir.interpreter.vyper.storage import VyperStorage


SENDER = 0x1000000000000000000000000000000000000001
ADDRESS = 0x2000000000000000000000000000000000000002
WORD = (1 << 256) - 1

PROGRAM = """# pragma version ^0.4.0

flag Role:
    A
    B
    C

struct Pair:
    a: uint256
    b: int128

items: public(DynArray[uint256, 3])
mp: public(HashMap[uint256, int128])
names: HashMap[String[8], uint256]
pair: public(Pair)
tag: public(bytes4)
role: public(Role)
entered: public(uint256)

@deploy
def __init__():
    self.role = Role.A

@external
def push(x: uint256):
    self.items.append(x)

@external
def pop_item() -> uint256:
    return self.items.pop()

@external
def put(k: uint256, v: int128, s: String[8]):
    self.mp[k] = v
    self.names[s] = k
    self.tag = 0x01020304

@external
def copies(v: uint8) -> uint256:
    p: Pair = self.pair
    p.a = convert(v, uint256)
    q: Pair = p
    q.a = p.a + 1
    self.pair = q
    return p.a * 1000 + self.pair.a

@external
def grant(r: Role):
    self.role = self.role | r

@external
def toggle() -> Role:
    self.role = ~self.role
    return self.role

@external
def defaults(a: uint8, b: uint256 = 7) -> uint256:
    return convert(a, uint256) * 100 + b

@external
@nonreentrant
def locked() -> uint256:
    self.entered += 1
    return self.entered

@external
@nonreentrant
def outer() -> bool:
    return raw_call(self, method_id("locked()"), revert_on_failure=False)

@external
def open_call() -> bool:
    return raw_call(self, method_id("locked()"), revert_on_failure=False)

@external
def check(x: uint256):
    assert x > 3, "small"

@external
def narrow(x: int256) -> uint8:
    return convert(x, uint8)
"""


@pytest.fixture(name="program")
def fixture_program(tmp_path: Path) -> Path:
    path = tmp_path / "semantics.vy"
    path.write_text(PROGRAM)
    return path


class Deployed:
    def __init__(self, path: Path, ssa: bool = False) -> None:
        slither = Slither(path.as_posix())
        self.contract = next(c for c in slither.contracts if c.name == path.stem)
        self.interpreter = Interpreter(self.contract.compilation_unit, ssa=ssa)
        result, _ = self.interpreter.deploy(self.contract, SENDER, ADDRESS)
        assert result.success

    def call(
        self, signature: str, types: Sequence[str] = (), args: Sequence[object] = ()
    ) -> TxResult:
        data = keccak(text=signature)[:4] + encode(list(types), list(args))
        return self.interpreter.transact(SENDER, ADDRESS, data)

    def returns(self, signature: str, types: Sequence[str], args: Sequence[object], kind: str):
        result = self.call(signature, types, args)
        assert result.success, f"{signature} reverted with 0x{result.output.hex()}"
        return decode([kind], result.output)[0]

    def slot_of(self, name: str) -> int:
        var = self.contract.get_state_variable_from_name(name)
        assert var is not None
        return self.interpreter.state_ref(self.interpreter.world.instances[ADDRESS], var).slot

    def word(self, slot: int) -> int:
        return self.interpreter.storage_of(ADDRESS).load(slot)


def _hash(*parts: bytes) -> int:
    return int.from_bytes(keccak(b"".join(parts)), "big")


def test_storage_layout(program: Path) -> None:
    c = Deployed(program)
    assert c.call("push(uint256)", ["uint256"], [5]).success
    assert c.call("push(uint256)", ["uint256"], [6]).success
    assert c.returns("pop_item()", [], [], "uint256") == 6
    items = c.slot_of("items")
    # The length, then the elements in place; the popped element stays
    assert [c.word(items + i) for i in range(3)] == [1, 5, 6]
    assert c.call(
        "put(uint256,int128,string)", ["uint256", "int128", "string"], [3, -2, "ab"]
    ).success
    mp, names = c.slot_of("mp"), c.slot_of("names")
    # keccak256(slot ++ key), signed values sign extended, String keys hashed first
    assert c.word(_hash(mp.to_bytes(32, "big"), (3).to_bytes(32, "big"))) == WORD - 1
    assert c.word(_hash(names.to_bytes(32, "big"), keccak(b"ab"))) == 3
    # bytesN are left aligned
    assert c.word(c.slot_of("tag")) == 0x01020304 << 224


def test_values_are_copied(program: Path) -> None:
    c = Deployed(program)
    assert c.returns("copies(uint8)", ["uint8"], [4], "uint256") == 4 * 1000 + 5
    pair = c.slot_of("pair")
    assert [c.word(pair), c.word(pair + 1)] == [5, 0]


def test_flags(program: Path) -> None:
    c = Deployed(program)
    assert c.call("grant(uint256)", ["uint256"], [4]).success
    assert c.returns("role()", [], [], "uint256") == 0b101
    assert c.returns("toggle()", [], [], "uint256") == 0b010
    # 8 is not a value of the flag: Vyper's ABI decoder reverts
    assert not c.call("grant(uint256)", ["uint256"], [8]).success


def test_default_arguments_and_reverts(program: Path) -> None:
    c = Deployed(program)
    assert c.returns("defaults(uint8)", ["uint8"], [3], "uint256") == 307
    assert c.returns("defaults(uint8,uint256)", ["uint8", "uint256"], [3, 1], "uint256") == 301
    assert c.call("check(uint256)", ["uint256"], [1]).output == error_string_data(b"small")
    narrowed = c.call("narrow(int256)", ["int256"], [300])
    assert not narrowed.success and narrowed.output == b""
    popped = c.call("pop_item()")
    assert not popped.success and popped.output == b""


@pytest.mark.parametrize("ssa", [False, True])
def test_reentrancy_lock(program: Path, ssa: bool) -> None:
    c = Deployed(program, ssa)
    # locked() is entered again while outer() holds the lock: the inner call fails
    assert c.returns("outer()", [], [], "bool") is False
    assert c.returns("entered()", [], [], "uint256") == 0
    assert c.returns("open_call()", [], [], "bool") is True
    assert c.returns("entered()", [], [], "uint256") == 1


def test_program_matches_evm(program: Path) -> None:
    pytest.importorskip("pyrevm")
    reports = run_file(program, "vyper", seed=3, transactions=150, ssa=True)
    assert [r.status for r in reports] == ["ok"], reports


DECIMALS = """# pragma version ^0.4.0

d: public(decimal)

@external
def arith(a: decimal, b: decimal) -> (decimal, decimal):
    self.d = a * b + 3.5
    return a / b, self.d

@external
def rounding(x: int128) -> (decimal, int128, int256, int256):
    y: decimal = convert(x, decimal) / 3.0
    return y, convert(y, int128), floor(y), ceil(y)
"""


def test_decimals(tmp_path: Path) -> None:
    path = tmp_path / "decimals.vy"
    path.write_text(DECIMALS)
    c = Deployed(path)
    scale = 10**10
    result = c.call("arith(int168,int168)", ["int168", "int168"], [15 * scale // 10, -2 * scale])
    # Products and quotients are truncated toward zero
    assert decode(["int168", "int168"], result.output) == (-75 * scale // 100, 5 * scale // 10)
    result = c.call("rounding(int128)", ["int128"], [-7])
    assert decode(["int168", "int128", "int256", "int256"], result.output) == (
        -23333333333,
        -2,
        -3,
        -2,
    )
    pytest.importorskip("pyrevm")
    reports = run_file(path, "vyper", seed=5, transactions=80, ssa=True)
    assert [r.status for r in reports] == ["ok"], reports


GETTERS = """# pragma version ^0.4.0

flag Role:
    A
    B
    C

bys: public(HashMap[String[4], uint256])
nested: public(HashMap[uint256, HashMap[Bytes[3], DynArray[uint256, 2]]])
byf: public(HashMap[Role, uint256])

@deploy
def __init__():
    self.bys["abcd"] = 1
    self.nested[1][b"xyz"] = [5, 6]
    self.byf[Role.B] = 3
"""

GETTER_CALLS: list[tuple[str, list[str], list[object]]] = [
    ("bys(string)", ["string"], ["abcd"]),
    # Keys longer than the bound of their declaration revert
    ("bys(string)", ["string"], ["abcde"]),
    ("nested(uint256,bytes,uint256)", ["uint256", "bytes", "uint256"], [1, b"xyz", 1]),
    ("nested(uint256,bytes,uint256)", ["uint256", "bytes", "uint256"], [1, b"wxyz", 0]),
    ("byf(uint256)", ["uint256"], [2]),
    # 8 is not a value of the flag
    ("byf(uint256)", ["uint256"], [8]),
]


def test_getters_check_calldata_like_vyper(tmp_path: Path) -> None:
    pytest.importorskip("pyrevm")
    path = tmp_path / "getters.vy"
    path.write_text(GETTERS)
    c = Deployed(path)
    assert c.returns("bys(string)", ["string"], ["abcd"], "uint256") == 1
    assert not c.call("bys(string)", ["string"], ["abcde"]).success
    assert not c.call("byf(uint256)", ["uint256"], [8]).success
    reports = run_file(path, "vyper", seed=1, transactions=40, ssa=True)
    assert [r.status for r in reports] == ["ok"], reports
    run = DifferentialRun(c.contract)
    code = contract_bytecode(c.contract)
    assert code is not None and run.deploy(code) is None
    mismatches = [
        run.transact(signature, SENDER, keccak(text=signature)[:4] + encode(types, args))
        for signature, types, args in GETTER_CALLS
    ]
    assert mismatches == [None] * len(GETTER_CALLS)


BYTES_COPIES = """# pragma version ^0.4.0
s: Bytes[100]

@external
def set_long(x: Bytes[100]):
    self.s = x

@external
def set_short(x: Bytes[10]):
    self.s = x
"""


def test_bytes_are_copied_to_storage_by_words(tmp_path: Path) -> None:
    """Vyper writes the length and ceil(length / 32) data words, or always one data word from
    an expression bounded by 32 bytes; the bytes past the length are unspecified."""
    path = tmp_path / "copies.vy"
    path.write_text(BYTES_COPIES)
    c = Deployed(path)
    s = c.slot_of("s")
    storage = c.interpreter.storage_of(ADDRESS)
    assert isinstance(storage, VyperStorage)
    assert c.call("set_long(bytes)", ["bytes"], [b"\xab" * 40]).success
    assert [c.word(s + i) for i in range(3)] == [40, int("ab" * 32, 16), int("ab" * 8, 16) << 192]
    assert storage.unspecified == {s + 2: (1 << 192) - 1}
    assert c.call("set_short(bytes)", ["bytes"], [b""]).success
    # The data word is written although the value is empty; the second word is left as it was
    assert [c.word(s + i) for i in range(3)] == [0, 0, int("ab" * 8, 16) << 192]
    assert storage.unspecified == {s + 1: WORD, s + 2: (1 << 192) - 1}
