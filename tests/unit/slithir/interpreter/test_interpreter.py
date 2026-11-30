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
    def __init__(self, slither: Slither, name: str, args: bytes = b"", value: int = 0) -> None:
        contract = slither.get_contract_from_name(name)[0]
        self.interpreter = Interpreter(contract.compilation_unit)
        self.interpreter.world.balances[SENDER] = 10**20
        self.deployment, _ = self.interpreter.deploy(contract, SENDER, ADDRESS, args, value)

    def call(
        self,
        signature: str,
        types: Sequence[str] = (),
        args: Sequence[object] = (),
        value: int = 0,
    ) -> TxResult:
        data = keccak(text=signature)[:4] + encode(list(types), list(args))
        return self.interpreter.transact(SENDER, ADDRESS, data, value)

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


def test_inline_assembly(slither_from_solidity_source) -> None:
    source = (
        "contract Asm { function f() external pure returns (uint256 r) { assembly { r := 1 } } }"
    )
    with slither_from_solidity_source(source, "0.8.19") as slither:
        assert Deployed(slither, "Asm").returns("f()", [], [], ["uint256"]) == (1,)
    # Before solc 0.6, the AST has the assembly as text, which Slither does not parse
    with slither_from_solidity_source(source, "0.5.17") as slither:
        c = Deployed(slither, "Asm")
        with pytest.raises(Unsupported):
            c.call("f()")


BUILTINS = """
uint256 constant SCALE = 10**18 + 1;
contract Logic {
    uint256 public stored;
    function set(uint256 v) external returns (uint256) { stored = v * 2; return stored; }
}
contract Builtins {
    enum Level { Low, Mid, High }
    uint256 public stored;
    uint256[] values;
    Logic logic = new Logic();
    function hashes(bytes calldata data) external pure returns (bytes20, bytes32) {
        return (ripemd160(data), sha256(data));
    }
    function recover(bytes32 h, uint8 v, bytes32 r, bytes32 s) external pure returns (address) {
        return ecrecover(h, v, r, s);
    }
    function delegated(uint256 v) external returns (bool ok, uint256 result) {
        bytes memory out;
        (ok, out) = address(logic).delegatecall(abi.encodeWithSignature("set(uint256)", v));
        result = abi.decode(out, (uint256));
    }
    function sizes() external view returns (bool, uint256) {
        return (address(logic).code.length > 0, address(this).balance);
    }
    function constants() external pure returns (uint256, uint256) {
        return (SCALE, uint256(type(Level).max));
    }
    function popUnchecked() external { unchecked { values.pop(); } }
    function packed(uint16 x) external view returns (bytes memory) {
        return abi.encodePacked(x, msg.sender, true);
    }
}
"""


def test_builtins_and_low_level_calls(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(BUILTINS, "0.8.19") as slither:
        c = Deployed(slither, "Builtins")
        assert c.deployment.success
        ripemd, sha = c.returns("hashes(bytes)", ["bytes"], [b"abc"], ["bytes20", "bytes32"])
        assert ripemd.hex() == "8eb208f7e05d987a9b044a8e98c6b087f15a0bfc"
        assert sha.hex() == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        # signature of keccak256("") by the private key 1 (address 0x7e5f...)
        digest = keccak(b"")
        from eth_keys import keys

        signature = keys.PrivateKey(b"\x00" * 31 + b"\x01").sign_msg_hash(digest)
        v, r, s = signature.v + 27, signature.r, signature.s
        recover = "recover(bytes32,uint8,bytes32,bytes32)"
        types = ["bytes32", "uint8", "bytes32", "bytes32"]
        signer = c.returns(recover, types, [digest, v, word(r), word(s)], ["address"])
        assert int(signer[0], 16) == 0x7E5F4552091A69125D5DFCB7B8C2659029395BDF
        assert c.returns(recover, types, [digest, 30, word(r), word(s)], ["address"]) == (
            "0x0000000000000000000000000000000000000000",
        )
        assert c.returns("delegated(uint256)", ["uint256"], [21], ["bool", "uint256"]) == (True, 42)
        assert c.returns("stored()", [], [], ["uint256"]) == (42,)
        assert c.returns("sizes()", [], [], ["bool", "uint256"]) == (True, 0)
        assert c.returns("constants()", [], [], ["uint256", "uint256"]) == (10**18 + 1, 2)
        assert c.call("popUnchecked()").output == panic_data(0x31)
        packed = c.returns("packed(uint16)", ["uint16"], [0x1234], ["bytes"])[0]
        assert packed == b"\x12\x34" + SENDER.to_bytes(20, "big") + b"\x01"


CONSTRUCTION = """
contract Building {
    uint256 public sizeInConstructor = 7;
    bool public lowLevelOk;
    constructor() {
        sizeInConstructor = address(this).code.length;
        (lowLevelOk, ) = address(this).call(abi.encodeWithSignature("ping()"));
    }
    function ping() external pure returns (uint256) { return 1; }
}
contract SelfCall {
    constructor() { this.ping(); }
    function ping() external pure returns (uint256) { return 1; }
}
"""


def test_contract_has_no_code_during_construction(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(CONSTRUCTION, "0.8.19") as slither:
        building = Deployed(slither, "Building")
        assert building.deployment.success
        assert building.returns("sizeInConstructor()", [], [], ["uint256"]) == (0,)
        assert building.returns("lowLevelOk()", [], [], ["bool"]) == (True,)
        assert not Deployed(slither, "SelfCall").deployment.success


LIFECYCLE = """
contract Base {
    uint256 x = 5;
    uint256 y = 6;
}
contract Shadowing is Base {
    uint256 x = 7;
    function both() external view returns (uint256, uint256) { return (x, y); }
}
interface Getter { function get(uint256) external view returns (uint256); }
contract ImplementedByVariable is Getter {
    mapping(uint256 => uint256) public override get;
    constructor() { get[1] = 11; }
}
contract Doomed {
    constructor() payable {}
    function destroy(address payable to) external { selfdestruct(to); }
    function hash(uint256 n) external view returns (bytes32) { return blockhash(n); }
}
"""


def test_shadowed_initializers_getters_and_selfdestruct(slither_from_solidity_source) -> None:
    source = LIFECYCLE.replace("is Base {\n    uint256 x = 7;", "is Base {\n    uint256 z = 7;")
    with slither_from_solidity_source(source, "0.8.19") as slither:
        shadowing = Deployed(slither, "Shadowing")
        assert shadowing.slot(0) == 5 and shadowing.slot(1) == 6 and shadowing.slot(2) == 7
        getter = Deployed(slither, "ImplementedByVariable")
        assert getter.returns("get(uint256)", ["uint256"], [1], ["uint256"]) == (11,)
        doomed = Deployed(slither, "Doomed")
        assert doomed.returns("hash(uint256)", ["uint256"], [0], ["bytes32"]) == (keccak(text="0"),)
        beneficiary = 0x3000000000000000000000000000000000000003
        world = doomed.interpreter.world
        world.balances[ADDRESS] = 99
        assert doomed.call(
            "destroy(address)", ["address"], [beneficiary.to_bytes(20, "big")]
        ).success
        assert world.balances[beneficiary] == 99
        assert ADDRESS in world.instances  # EIP-6780: only sends the balance


def test_shadowed_state_variables_keep_their_initializers(slither_from_solidity_source) -> None:
    """Before 0.6 a derived contract can redeclare a state variable of its base."""
    source = """
    contract Base { uint256 x = 5; uint256 y = 6; }
    contract Middle is Base { uint256 x = 7; }
    contract Last is Middle { uint256 x = 8; }
    """
    with slither_from_solidity_source(source, "0.5.17") as slither:
        last = Deployed(slither, "Last")
        assert [last.slot(i) for i in range(4)] == [5, 6, 7, 8]


IR_GAPS = """
contract Root {
    uint256 public trace;
    constructor(uint256 x) { trace = trace * 100 + x; }
}
contract ViaList is Root(42) {}
contract Middle is Root {
    constructor(uint256 y) Root(y + 1) { trace = trace * 100 + 9; }
}
contract Leaf is Middle(5) {}
contract Gaps {
    event Raw(uint256 indexed value) anonymous;
    function() external pure returns (uint256) stored;
    function emitRaw(uint256 value) external { emit Raw(value); }
    function window(bytes calldata data, uint256 start, uint256 end)
        external pure returns (bytes memory)
    {
        return data[start:end];
    }
    function one() external pure returns (uint256) { return 1; }
    function viaPointer() external returns (uint256) {
        stored = this.one;
        return stored();
    }
    function zeroInternal() external pure returns (uint256) {
        function() internal pure returns (uint256) f;
        return f();
    }
    function zeroExternal() external pure returns (uint256) {
        function() external pure returns (uint256) f;
        return f();
    }
    function constants() external pure returns (bytes4, bytes memory) {
        return (this.one.selector, hex"ff00");
    }
}
"""


def test_inheritance_list_constructor_arguments(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(IR_GAPS, "0.8.19") as slither:
        via_list = Deployed(slither, "ViaList")
        assert via_list.deployment.success
        assert via_list.returns("trace()", [], [], ["uint256"]) == (42,)
        leaf = Deployed(slither, "Leaf")
        assert leaf.deployment.success
        assert leaf.returns("trace()", [], [], ["uint256"]) == (609,)


def test_anonymous_events_slices_and_function_pointers(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(IR_GAPS, "0.8.19") as slither:
        c = Deployed(slither, "Gaps")
        assert c.call("emitRaw(uint256)", ["uint256"], [7]).logs[0].topics == (word(7),)
        window = "window(bytes,uint256,uint256)"
        types = ["bytes", "uint256", "uint256"]
        assert c.returns(window, types, [b"abcdef", 1, 3], ["bytes"]) == (b"bc",)
        out_of_bounds = c.call(window, types, [b"abcdef", 1, 7])
        assert not out_of_bounds.success and out_of_bounds.output == b""
        assert not c.call(window, types, [b"abcdef", 3, 2]).success
        assert c.returns("viaPointer()", [], [], ["uint256"]) == (1,)
        assert c.call("zeroInternal()").output == panic_data(0x51)
        zero_external = c.call("zeroExternal()")
        assert not zero_external.success and zero_external.output == b""
        selector, data = c.returns("constants()", [], [], ["bytes4", "bytes"])
        assert selector == keccak(text="one()")[:4] and data == b"\xff\x00"


AGAINST_SOLC = """
contract Getter { uint256 public x = 5; }
contract NoConstructor { uint256 y; }
contract PayableBase { constructor() payable {} }
contract InheritsPayable is PayableBase {}
contract NonPayableBase { uint256 z; constructor() { z = 1; } }
contract PayableOverBase is NonPayableBase { constructor() payable {} }
contract Reverter {
    function fail() external pure { revert("no"); }
    function arg() external pure returns (uint256) { revert("arg"); }
}
contract Logic {
    uint256 public x;
    function f(address r) external { try Reverter(r).fail() {} catch {} x = 42; }
}
contract Proxy {
    uint256 public x;
    function run(address logic, address r) external returns (bool ok) {
        (ok, ) = logic.delegatecall(abi.encodeWithSignature("f(address)", r));
    }
}
contract Created { constructor(uint256) {} }
contract Tryer {
    enum Color { Red, Green, Blue }
    event Ev(uint256 a);
    event Ev(int256 a);
    function one(uint256) external pure returns (uint256) { return 1; }
    function bad() external pure returns (uint256) { revert("in"); }
    function argOfCall(address r) external returns (uint256) {
        try this.one(Reverter(r).arg()) returns (uint256 v) { return v; } catch { return 99; }
    }
    function argOfNew(address r) external returns (uint256) {
        try new Created(Reverter(r).arg()) returns (Created) { return 1; } catch { return 99; }
    }
    function argOfPointer(address r) external returns (uint256) {
        function(uint256) external returns (uint256) f = this.one;
        try f(Reverter(r).arg()) returns (uint256 v) { return v; } catch { return 99; }
    }
    function pointer() external returns (uint256) {
        function() external returns (uint256) f = this.bad;
        try f() returns (uint256 v) { return v; } catch Error(string memory) { return 77; }
    }
    function color(Color c) external pure returns (uint256) { return uint256(c); }
    function emitSigned() external { emit Ev(int256(-1)); }
}
"""


def _deploy_all(slither: Slither, *names: str) -> tuple[Interpreter, dict[str, int]]:
    """Deploy each contract in one interpreter, at the address CREATE gives it."""
    interpreter = Interpreter(slither.get_contract_from_name(names[0])[0].compilation_unit)
    interpreter.world.balances[SENDER] = 10**20
    addresses: dict[str, int] = {}
    for name in names:
        result, address = interpreter.deploy(slither.get_contract_from_name(name)[0], SENDER)
        assert result.success, f"{name} reverted"
        addresses[name] = address
    return interpreter, addresses


def _call_at(
    interpreter: Interpreter,
    address: int,
    signature: str,
    types: Sequence[str] = (),
    args: Sequence[object] = (),
) -> TxResult:
    data = keccak(text=signature)[:4] + encode(list(types), list(args))
    return interpreter.transact(SENDER, address, data)


def test_public_getters_are_not_payable(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(AGAINST_SOLC, "0.8.19") as slither:
        c = Deployed(slither, "Getter")
        assert c.returns("x()", [], [], ["uint256"]) == (5,)
        assert not c.call("x()", value=1).success


def test_only_a_payable_constructor_of_the_contract_accepts_value(
    slither_from_solidity_source,
) -> None:
    """solc's implicit constructor is not payable, whatever its bases declare."""
    accepts = {"NoConstructor": False, "InheritsPayable": False, "PayableOverBase": True}
    with slither_from_solidity_source(AGAINST_SOLC, "0.8.19") as slither:
        for name, expected in accepts.items():
            assert Deployed(slither, name, value=1).deployment.success is expected, name
            assert Deployed(slither, name).deployment.success, name


def test_delegatecall_keeps_writing_after_a_reverted_inner_call(
    slither_from_solidity_source,
) -> None:
    with slither_from_solidity_source(AGAINST_SOLC, "0.8.19") as slither:
        interpreter, at = _deploy_all(slither, "Reverter", "Logic", "Proxy")
        args = [at["Logic"].to_bytes(20, "big"), at["Reverter"].to_bytes(20, "big")]
        run = _call_at(interpreter, at["Proxy"], "run(address,address)", ["address"] * 2, args)
        assert decode(["bool"], run.output) == (True,)
        assert interpreter.storage_of(at["Proxy"]).load(0) == 42
        assert interpreter.storage_of(at["Logic"]).load(0) == 0


@pytest.mark.parametrize("ssa", [False, True])
def test_try_catches_only_the_reverts_of_its_call(slither_from_solidity_source, ssa: bool) -> None:
    """A revert while evaluating the arguments of the try call propagates."""
    with slither_from_solidity_source(AGAINST_SOLC, "0.8.19") as slither:
        interpreter, at = _deploy_all(slither, "Reverter", "Tryer")
        interpreter.ssa = ssa
        reverter = [at["Reverter"].to_bytes(20, "big")]
        for name in ("argOfCall", "argOfNew", "argOfPointer"):
            result = _call_at(interpreter, at["Tryer"], f"{name}(address)", ["address"], reverter)
            assert not result.success and result.output == error_string_data(b"arg"), name
        caught = _call_at(interpreter, at["Tryer"], "pointer()")
        assert decode(["uint256"], caught.output) == (77,)


def test_enum_arguments_out_of_range_revert(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(AGAINST_SOLC, "0.8.19") as slither:
        c = Deployed(slither, "Tryer")
        assert c.returns("color(uint8)", ["uint8"], [2], ["uint256"]) == (2,)
        out_of_range = c.call("color(uint8)", ["uint8"], [3])
        assert not out_of_range.success and out_of_range.output == b""


def test_overloaded_events_with_as_many_parameters(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(AGAINST_SOLC, "0.8.19") as slither:
        log = Deployed(slither, "Tryer").call("emitSigned()").logs[0]
        assert log.topics == (keccak(text="Ev(int256)"),)
        assert log.data == encode(["int256"], [-1])


RECURSION = """
contract Rec {
    function rec(uint256 n) internal pure returns (uint256) {
        if (n == 0) return 0;
        return rec(n - 1) + 1;
    }
    function f(uint256 n) external pure returns (uint256) { return rec(n); }
}
"""


def test_recursion_depth_follows_the_evm_stack(slither_from_solidity_source) -> None:
    """Between the depth that surely fits the 1024 words of the EVM stack and the depth that
    surely overflows it, the outcome is unknown: never a success the EVM may not have."""
    with slither_from_solidity_source(RECURSION, "0.8.19") as slither:
        c = Deployed(slither, "Rec")
        assert c.returns("f(uint256)", ["uint256"], [50], ["uint256"]) == (50,)
        with pytest.raises(Unsupported):
            c.call("f(uint256)", ["uint256"], [400])
        assert not c.call("f(uint256)", ["uint256"], [600]).success


UNMODELLED_ASSEMBLY = """
contract Asm {
    function freePointer() external pure returns (uint256 p) {
        assembly { p := mload(0x40) }
    }
    function dirty() external pure returns (uint8 r) {
        assembly { r := 0x1234 }
    }
    function pointerInMemory() external pure returns (uint256) {
        uint256[] memory a = new uint256[](2);
        assembly { mstore(add(a, 0x20), 7) }
        return a[0];
    }
}
"""


def test_assembly_reports_what_it_does_not_model(slither_from_solidity_source) -> None:
    """Solidity allocations do not move the interpreter's free memory pointer like solc's, and
    solc handles dirty bits depending on their use: neither may leave assembly as a value."""
    with slither_from_solidity_source(UNMODELLED_ASSEMBLY, "0.8.19") as slither:
        c = Deployed(slither, "Asm")
        for signature in ("freePointer()", "dirty()"):
            with pytest.raises(Unsupported):
                c.call(signature)
        assert c.returns("pointerInMemory()", [], [], ["uint256"]) == (7,)
