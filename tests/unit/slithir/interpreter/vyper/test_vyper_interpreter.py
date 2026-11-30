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


SENDER = 0x1000000000000000000000000000000000000001
ADDRESS = 0x2000000000000000000000000000000000000002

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
