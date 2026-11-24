"""Execution semantics of the SlithIR interpreter, checked against hand-computed results."""

from collections.abc import Sequence

import pytest
from eth_abi.abi import decode, encode
from eth_utils.crypto import keccak

from slither import Slither
from slither.slithir.interpreter import Interpreter, TxResult, Unsupported
from slither.slithir.interpreter.errors import error_string_data, panic_data

SENDER = 0x1000000000000000000000000000000000000001
ADDRESS = 0x2000000000000000000000000000000000000002


class Deployed:
    def __init__(self, slither: Slither, name: str, args: bytes = b"") -> None:
        contract = slither.get_contract_from_name(name)[0]
        self.interpreter = Interpreter(contract.compilation_unit)
        self.interpreter.world.balances[SENDER] = 10**20
        self.deployment, _ = self.interpreter.deploy(contract, SENDER, ADDRESS, args)

    def call(
        self, signature: str, types: Sequence[str] = (), args: Sequence[object] = ()
    ) -> TxResult:
        data = keccak(text=signature)[:4] + encode(list(types), list(args))
        return self.interpreter.transact(SENDER, ADDRESS, data)

    def returns(
        self, signature: str, types: Sequence[str], args: Sequence[object], returns: Sequence[str]
    ) -> tuple:
        result = self.call(signature, types, args)
        assert result.success, f"{signature} reverted with 0x{result.output.hex()}"
        return decode(list(returns), result.output)

    def slot(self, slot: int) -> int:
        return self.interpreter.storage_of(ADDRESS).load(slot)


def word(value: int) -> bytes:
    return value.to_bytes(32, "big")


ARITHMETIC = """
contract Arithmetic {
    function add(uint8 a, uint8 b) external pure returns (uint8) { return a + b; }
    function addUnchecked(uint8 a, uint8 b) external pure returns (uint8) {
        unchecked { return a + b; }
    }
    function div(int8 a, int8 b) external pure returns (int8) { return a / b; }
    function mod(int16 a, int16 b) external pure returns (int16) { return a % b; }
    function shr(int16 a, uint8 s) external pure returns (int16) { return a >> s; }
    function pow(uint16 a, uint8 e) external pure returns (uint16) { return a ** e; }
    function literals(int16 y) external pure returns (int8, int256, int16) {
        int8 x = -128;
        return (x, -(2**255), -5 * y);
    }
    function convert(int16 a) external pure returns (uint16, int8, bytes2, uint8) {
        return (uint16(a), int8(a), bytes2(uint16(a)), uint8(bytes1(bytes2(uint16(a)))));
    }
}
"""


def test_integer_semantics(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(ARITHMETIC, "0.8.19") as slither:
        c = Deployed(slither, "Arithmetic")
        overflow = panic_data(0x11)
        assert c.call("add(uint8,uint8)", ["uint8", "uint8"], [200, 100]).output == overflow
        assert c.returns(
            "addUnchecked(uint8,uint8)", ["uint8", "uint8"], [200, 100], ["uint8"]
        ) == (44,)
        assert c.returns("div(int8,int8)", ["int8", "int8"], [-7, 2], ["int8"]) == (-3,)
        assert c.call("div(int8,int8)", ["int8", "int8"], [-128, -1]).output == overflow
        assert c.call("div(int8,int8)", ["int8", "int8"], [1, 0]).output == panic_data(0x12)
        assert c.returns("mod(int16,int16)", ["int16", "int16"], [-7, 3], ["int16"]) == (-1,)
        assert c.returns("shr(int16,uint8)", ["int16", "uint8"], [-7, 1], ["int16"]) == (-4,)
        assert c.returns("pow(uint16,uint8)", ["uint16", "uint8"], [2, 15], ["uint16"]) == (32768,)
        assert c.call("pow(uint16,uint8)", ["uint16", "uint8"], [2, 16]).output == overflow
        assert c.returns("literals(int16)", ["int16"], [3], ["int8", "int256", "int16"]) == (
            -128,
            -(2**255),
            -15,
        )
        assert c.call("literals(int16)", ["int16"], [7000]).output == overflow
        converted = c.returns(
            "convert(int16)", ["int16"], [-2], ["uint16", "int8", "bytes2", "uint8"]
        )
        assert converted == (65534, -2, b"\xff\xfe", 255)


STORAGE = """
contract Layout {
    uint8 a = 7;
    uint16 b;
    address c;
    mapping(uint256 => uint256) m;
    uint64[] items;
    string text;
    struct Pair { uint128 x; uint128 y; uint8[] list; }
    Pair pair;
    function set(string calldata t) external {
        b = 0x1234;
        c = address(0xdead);
        m[5] = 9;
        items.push(1);
        items.push(2);
        items.push(3);
        text = t;
        Pair storage p = pair;
        p.y = 4;
        p.list.push(6);
    }
    function copy() external returns (uint128) {
        Pair memory local = pair;
        local.y = 100;
        return pair.y + local.y;
    }
    function clear() external { delete pair; items.pop(); }
}
"""


def test_storage_layout(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(STORAGE, "0.8.19") as slither:
        c = Deployed(slither, "Layout")
        long_text = b"x" * 40
        assert c.call("set(string)", ["string"], [long_text.decode()]).success
        assert c.slot(0) == 7 | (0x1234 << 8) | (0xDEAD << 24)
        assert c.slot(int.from_bytes(keccak(word(5) + word(1)), "big")) == 9
        assert c.slot(2) == 3
        items = int.from_bytes(keccak(word(2)), "big")
        assert c.slot(items) == 1 | (2 << 64) | (3 << 128)
        assert c.slot(3) == 2 * 40 + 1
        text = int.from_bytes(keccak(word(3)), "big")
        assert (
            c.slot(text).to_bytes(32, "big") + c.slot(text + 1).to_bytes(32, "big")[:8] == long_text
        )
        assert c.slot(4) == 4 << 128
        assert c.slot(5) == 1
        assert c.returns("copy()", [], [], ["uint128"]) == (104,)
        assert c.call("clear()").success
        assert (c.slot(4), c.slot(5), c.slot(2), c.slot(items)) == (0, 0, 2, 1 | (2 << 64))


ERRORS = """
contract Errors {
    enum E { A, B }
    error Bad(uint256 code, string why);
    uint256[] values;
    function req(uint256 x) external pure { require(x > 1, "too small"); }
    function custom() external pure { revert Bad(7, "no"); }
    function failAssert() external pure { assert(false); }
    function outOfBounds() external view returns (uint256) { return values[3]; }
    function enumOf(uint8 x) external pure returns (E) { return E(x); }
    function popEmpty() external { values.pop(); }
}
"""


def test_revert_data(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(ERRORS, "0.8.19") as slither:
        c = Deployed(slither, "Errors")
        assert c.call("req(uint256)", ["uint256"], [1]).output == error_string_data(b"too small")
        assert c.call("req(uint256)", ["uint256"], [2]).success
        bad = keccak(text="Bad(uint256,string)")[:4] + encode(["uint256", "string"], [7, "no"])
        assert c.call("custom()").output == bad
        assert c.call("failAssert()").output == panic_data(0x01)
        assert c.call("outOfBounds()").output == panic_data(0x32)
        assert c.call("enumOf(uint8)", ["uint8"], [1]).success
        assert c.call("enumOf(uint8)", ["uint8"], [2]).output == panic_data(0x21)
        assert c.call("popEmpty()").output == panic_data(0x31)


CALLS = """
contract Base {
    uint256 public trace;
    uint256 public seed = 3;
    constructor(uint256 x) { trace = trace * 10 + x + seed; }
    function hook() internal virtual returns (uint256) { return 1; }
    function run() public returns (uint256) { return hook(); }
}
contract Derived is Base {
    event Ran(uint256 indexed value, string note);
    uint256 public later = 5;
    modifier around(uint256 v) { trace = trace * 10 + v; _; trace = trace * 10 + 9; }
    constructor() Base(2) { trace = trace * 10 + later; }
    function hook() internal override returns (uint256) { return super.hook() + 10; }
    function guarded() external around(4) returns (uint256 r) {
        r = run();
        emit Ran(r, "ok");
    }
    function viaThis(uint256 x) external returns (uint256) { return this.twice(x); }
    function twice(uint256 x) external pure returns (uint256) {
        require(x < 100, "big");
        return 2 * x;
    }
    function tryIt(uint256 x) external returns (uint256 r, string memory reason) {
        try this.twice(x) returns (uint256 v) { r = v; } catch Error(string memory why) { reason = why; }
    }
    function swap(uint256 a, uint256 b) external pure returns (uint256, uint256) {
        (a, b) = (b, a);
        return (a, b);
    }
}
"""


def test_calls_modifiers_and_constructors(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(CALLS, "0.8.19") as slither:
        c = Deployed(slither, "Derived")
        assert c.deployment.success
        assert c.returns("trace()", [], [], ["uint256"]) == (55,)
        result = c.call("guarded()")
        assert decode(["uint256"], result.output) == (11,)
        assert result.logs[0].topics == (keccak(text="Ran(uint256,string)"), word(11))
        assert result.logs[0].data == encode(["string"], ["ok"])
        assert c.returns("trace()", [], [], ["uint256"]) == (5549,)
        assert c.returns("viaThis(uint256)", ["uint256"], [21], ["uint256"]) == (42,)
        assert c.call("viaThis(uint256)", ["uint256"], [200]).output == error_string_data(b"big")
        assert c.returns("tryIt(uint256)", ["uint256"], [4], ["uint256", "string"]) == (8, "")
        assert c.returns("tryIt(uint256)", ["uint256"], [400], ["uint256", "string"]) == (0, "big")
        assert c.returns("swap(uint256,uint256)", ["uint256"] * 2, [1, 2], ["uint256"] * 2) == (
            2,
            1,
        )


def test_inline_assembly_is_unsupported(slither_from_solidity_source) -> None:
    source = (
        "contract Asm { function f() external pure returns (uint256 r) { assembly { r := 1 } } }"
    )
    with slither_from_solidity_source(source, "0.8.19") as slither:
        c = Deployed(slither, "Asm")
        with pytest.raises(Unsupported):
            c.call("f()")
