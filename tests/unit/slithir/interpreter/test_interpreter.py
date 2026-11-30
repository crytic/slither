"""Execution semantics of the SlithIR interpreter, checked against hand-computed results."""

from collections.abc import Sequence

from eth_abi.abi import decode, encode
from eth_utils.crypto import keccak

from slither import Slither
from slither.slithir.interpreter import Interpreter, TxResult
from slither.slithir.interpreter.errors import panic_data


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


def test_only_a_payable_constructor_of_the_contract_accepts_value(
    slither_from_solidity_source,
) -> None:
    """solc's implicit constructor is not payable, whatever its bases declare."""
    accepts = {"NoConstructor": False, "InheritsPayable": False, "PayableOverBase": True}
    with slither_from_solidity_source(AGAINST_SOLC, "0.8.19") as slither:
        for name, expected in accepts.items():
            assert Deployed(slither, name, value=1).deployment.success is expected, name
            assert Deployed(slither, name).deployment.success, name


def test_overloaded_events_with_as_many_parameters(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(AGAINST_SOLC, "0.8.19") as slither:
        log = Deployed(slither, "Tryer").call("emitSigned()").logs[0]
        assert log.topics == (keccak(text="Ev(int256)"),)
        assert log.data == encode(["int256"], [-1])
