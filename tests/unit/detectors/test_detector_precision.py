"""Regression tests for false positives and false negatives of detectors."""

import shutil
from pathlib import Path

import pytest

from slither import Slither
from slither.detectors.functions.dead_code import DeadCode

from slither.detectors.attributes.locked_ether import LockedEther
from slither.detectors.reentrancy.reentrancy_balance import ReentrancyBalance
from slither.detectors.reentrancy.reentrancy_benign import ReentrancyBenign
from slither.detectors.reentrancy.reentrancy_eth import ReentrancyEth
from slither.detectors.reentrancy.reentrancy_no_gas import ReentrancyNoGas
from slither.detectors.reentrancy.reentrancy_read_before_write import ReentrancyReadBeforeWritten
from slither.detectors.reentrancy.transaction_order_dependence import (
    TransactionOrderDependence,
)
from slither.detectors.statements.boolean_constant_misuse import BooleanConstantMisuse
from slither.detectors.statements.controlled_delegatecall import ControlledDelegateCall
from slither.detectors.statements.ecrecover import Ecrecover
from slither.detectors.statements.evaluation_order import EvaluationOrder
from slither.detectors.statements.type_based_tautology import TypeBasedTautology
from slither.detectors.statements.write_after_write import WriteAfterWrite
from slither.detectors.variables.uninitialized_local_variables import UninitializedLocalVars

SIGNED_RANGE = """
pragma solidity 0.8.30;
contract T {
    function strictlyAboveMin(int8 x) external pure returns (bool) { return x > -128; }
    function atLeastAboveMin(int8 x) external pure returns (bool) { return x >= -127; }
    function atLeastMin(int8 x) external pure returns (bool) { return x >= -128; }
    function belowMin(int8 x) external pure returns (bool) { return x < -128; }
}
"""


def _descriptions(slither, detector) -> list[str]:
    slither.register_detector(detector)
    return [r["description"] for results in slither.run_detectors() for r in results]


def test_tautology_signed_range_includes_minimum(slither_from_solidity_source) -> None:
    """int8 ranges over [-128, 127]: `x > -128` and `x >= -127` can be false."""
    with slither_from_solidity_source(SIGNED_RANGE, "0.8.30") as slither:
        descriptions = _descriptions(slither, TypeBasedTautology)
    reported = sorted(d.split("(")[0] for d in descriptions)
    assert reported == ["T.atLeastMin", "T.belowMin"]


ECRECOVER_SOURCE = """
pragma solidity 0.8.30;
contract E {
    event Signed(address signer);
    mapping(address => mapping(bytes32 => bool)) used;
    mapping(bytes32 => bool) usedFlat;
    uint counter;
    function emitted(bytes32 d, uint8 v, bytes32 r, bytes32 s) external {
        address signer = ecrecover(d, v, r, s);
        require(signer != address(0));
        emit Signed(ecrecover(d, v, r, s));
        usedFlat[d] = true;
        counter += 1;
    }
    function nestedRecord(bytes32 d, uint8 v, bytes32 r, bytes32 s) external {
        address signer = ecrecover(d, v, r, s);
        require(signer != address(0));
        require(!used[msg.sender][d]);
        used[msg.sender][d] = true;
        counter += 1;
    }
    function unrecorded(bytes32 d, uint8 v, bytes32 r, bytes32 s) external {
        address signer = ecrecover(d, v, r, s);
        require(signer != address(0));
        used[msg.sender][bytes32(0)] = true;
        counter += 1;
    }
}
"""


def test_ecrecover_event_and_nested_record(slither_from_solidity_source) -> None:
    """Emitting the recovered address authorizes nothing, and recording the digest in a
    nested mapping protects against replay."""
    with slither_from_solidity_source(ECRECOVER_SOURCE, "0.8.30") as slither:
        descriptions = _descriptions(slither, Ecrecover)
    assert len(descriptions) == 1
    assert descriptions[0].startswith("E.unrecorded(")
    assert "without replay protection" in descriptions[0]


ECRECOVER_INHERITED = """
pragma solidity 0.8.30;
contract Base {
    address owner;
    function withdraw(uint amount, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 digest = keccak256(abi.encode(amount));
        require(ecrecover(digest, v, r, s) == owner);
        payable(msg.sender).transfer(amount);
    }
}
contract Vault is Base {}
contract OtherVault is Base {}
"""


def test_ecrecover_function_of_inherited_contract(slither_from_solidity_source) -> None:
    """A function declared in a contract that others inherit is analyzed, once, and sending
    ether is a state change that a replayed signature repeats."""
    with slither_from_solidity_source(ECRECOVER_INHERITED, "0.8.30") as slither:
        descriptions = _descriptions(slither, Ecrecover)
    assert len(descriptions) == 2
    assert all(d.startswith("Base.withdraw(") for d in descriptions)
    assert any("without a zero check" in d for d in descriptions)
    assert any("without replay protection" in d for d in descriptions)


ECRECOVER_JOIN = """
pragma solidity 0.8.30;
contract J {
    address owner;
    function joined(bytes32 d, uint8 v, bytes32 r, bytes32 s, bool c) external view returns (bool) {
        address signer;
        if (c) { signer = ecrecover(d, v, r, s); } else { signer = ecrecover(d, v, s, r); }
        return signer == owner;
    }
}
"""


def test_ecrecover_result_merged_at_a_join(slither_from_solidity_source) -> None:
    """The recovered address is followed through the SSA join of the branches."""
    with slither_from_solidity_source(ECRECOVER_JOIN, "0.8.30") as slither:
        descriptions = _descriptions(slither, Ecrecover)
    assert len(descriptions) == 1
    assert descriptions[0].startswith("J.joined(")
    assert "without a zero check" in descriptions[0]


ECRECOVER_LIBRARY = """
pragma solidity 0.8.30;
library SigLib {
    function recover(bytes32 d, uint8 v, bytes32 r, bytes32 s) internal pure returns (address) {
        return ecrecover(d, v, r, s);
    }
}
contract L {
    using SigLib for bytes32;
    address owner;
    function viaLibrary(bytes32 d, uint8 v, bytes32 r, bytes32 s) external view returns (bool) {
        return SigLib.recover(d, v, r, s) == owner;
    }
    function viaUsingFor(bytes32 d, uint8 v, bytes32 r, bytes32 s) external view returns (bool) {
        return d.recover(v, r, s) == owner;
    }
}
"""


def test_ecrecover_library_wrapper(slither_from_solidity_source) -> None:
    """A library function returning the recovered address is a wrapper like an internal one."""
    with slither_from_solidity_source(ECRECOVER_LIBRARY, "0.8.30") as slither:
        descriptions = _descriptions(slither, Ecrecover)
    reported = sorted(d.split("(")[0] for d in descriptions)
    assert reported == ["L.viaLibrary", "L.viaUsingFor"]


UNINITIALIZED_ZEROED = """
pragma solidity 0.8.30;
contract U {
    struct S { uint x; uint y; }
    function readOther() external pure returns (uint) { S memory s; s.x = s.y + 1; return s.x; }
    function compound() external pure returns (uint) { S memory s; s.x += 1; return s.x; }
    function element() external pure returns (uint) {
        uint[3] memory a;
        a[0] = a[1] + 1;
        return a[0];
    }
    function filledInLoop() external pure returns (address[8] memory foo) {
        address[8] memory bar;
        for (uint i = 0; i < 8; i++) { bar[i] = address(1); }
        return bar;
    }
    function scalar() external pure returns (uint) {
        uint z;
        return z;
    }
}
"""


def test_uninitialized_local_zero_allocated(slither_from_solidity_source) -> None:
    """crytic/slither#884: memory structs and fixed-size memory arrays are allocated and zeroed
    at their declaration, whatever path reaches their reads."""
    with slither_from_solidity_source(UNINITIALIZED_ZEROED, "0.8.30") as slither:
        descriptions = _descriptions(slither, UninitializedLocalVars)
    reported = sorted(d.split(" ")[0] for d in descriptions)
    assert reported == ["U.scalar().z"]


REQUIRE_CUSTOM_ERROR = """
pragma solidity 0.8.28;
contract Vault {
    error Empty(address user);
    mapping(address => uint256) public balances;
    function withdraw() external {
        uint256 amount = balances[msg.sender];
        require(amount > 0, Empty(msg.sender));
        (bool ok, ) = msg.sender.call{value: amount}("");
        require(ok);
        balances[msg.sender] = 0;
    }
}
"""


def test_reentrancy_after_require_with_custom_error(slither_from_solidity_source) -> None:
    """crytic/slither#3163: `require(c, E())` does not end every path, so the write after the
    call is reported"""
    with slither_from_solidity_source(REQUIRE_CUSTOM_ERROR, "0.8.28") as slither:
        descriptions = _descriptions(slither, ReentrancyEth)
    assert [d.split(" (")[0] for d in descriptions] == ["Reentrancy in Vault.withdraw()"]


SHORT_CIRCUIT = """
pragma solidity 0.8.30;
contract S {
    address owner;
    uint[] arr;
    mapping(address => bool) ok;
    function h(uint x) internal returns (bool) { return x > 1; }
    function inIf(uint x) external returns (bool) {
        if (!h(x) && h(x + 1)) return false;
        return true;
    }
    function inOr(uint x) external {
        if (x == 0 || arr[x] == 1) { ok[msg.sender] = true; }
    }
    function nested(uint x) external returns (bool) {
        return (x != 0 && h(x)) || msg.sender == owner;
    }
    function negated(uint x) external returns (bool) {
        if (!(x != 0 && h(x))) return false;
        return true;
    }
    function loop(uint x) external {
        while (x > 0 && h(x)) { x--; }
    }
    function written(bool b) external pure returns (bool) {
        return true || b;
    }
}
"""


def test_boolean_cst_ignores_short_circuit_lowering(slither_from_solidity_source) -> None:
    """`a && b` with a side-effecting `b` is lowered to branches: the constant result of the
    skipped operand is not written in the source, so only `true || b` is reported"""
    with slither_from_solidity_source(SHORT_CIRCUIT, "0.8.30") as slither:
        descriptions = _descriptions(slither, BooleanConstantMisuse)
    assert [d.split("(")[0] for d in descriptions] == ["S.written"]


OVERWRITTEN_RECIPIENT = """
pragma solidity 0.8.30;
contract Child { constructor() payable {} receive() external payable {} }
contract T {
    Child child;
    function setChild(Child c) external { child = c; }
    function deploy() external payable {
        child = new Child();
        payable(address(child)).transfer(msg.value);
    }
    function pay() external { payable(address(child)).transfer(1); }
    function payOld() external {
        Child old = child;
        child = new Child();
        payable(address(old)).transfer(1);
    }
}
"""


def test_tod_ignores_slot_written_before_the_transfer(slither_from_solidity_source) -> None:
    """`deploy` pays the contract it just stored: another transaction writing `child` first
    does not change the recipient. `payOld` pays the value stored before the transaction."""
    with slither_from_solidity_source(OVERWRITTEN_RECIPIENT, "0.8.30") as slither:
        descriptions = _descriptions(slither, TransactionOrderDependence)
    reported = sorted(d.split(" (")[0] for d in descriptions)
    assert reported == [
        "Transaction order dependence in T.pay()",
        "Transaction order dependence in T.payOld()",
    ]


REMOTE_WRITE = """
pragma solidity 0.8.30;
contract Vault {
    mapping(address => uint) public bal;
    function deposit() external payable { bal[msg.sender] += msg.value; }
    function withdraw(uint a) external { bal[msg.sender] -= a; payable(msg.sender).transfer(a); }
}
contract User {
    Vault immutable vault;
    constructor(Vault v) { vault = v; }
    function run() external {
        vault.deposit{value: 1}();
        vault.withdraw(1);
    }
    receive() external payable {}
}
"""


def test_reentrancy_ignores_writes_in_the_called_contract(slither_from_solidity_source) -> None:
    """`vault.withdraw` writes the vault's storage, not User's: User holds no stale state,
    and the vault's own reentrancy is reported on the vault"""
    with slither_from_solidity_source(REMOTE_WRITE, "0.8.30") as slither:
        for detector in (
            ReentrancyEth,
            ReentrancyReadBeforeWritten,
            ReentrancyBenign,
            ReentrancyNoGas,
        ):
            slither.register_detector(detector)
        descriptions = [r["description"] for rs in slither.run_detectors() for r in rs]
    assert [d for d in descriptions if "User." in d] == []


REREAD_CALL_TARGET = """
pragma solidity 0.8.30;
interface IToken { function mint(address to) external; function burn(address to) external; }
contract User {
    IToken token;
    mapping(address => uint) shares;
    function setToken(IToken t) external { token = t; }
    function setShare(uint s) external { shares[msg.sender] = s; }
    function run() external {
        token.mint(address(this));
        token.burn(address(this));
    }
    function pay(address payable other) external {
        (bool ok, ) = payable(msg.sender).call{value: shares[msg.sender]}("");
        require(ok);
        (ok, ) = other.call{value: shares[msg.sender]}("");
        require(ok);
    }
}
"""


def test_destructive_read_only_reported_for_payments(slither_from_solidity_source) -> None:
    """A slot read again after a call is a hazard when it computes a payment (`pay`), not when
    it is the target of a call that moves no ether (`run`)"""
    with slither_from_solidity_source(REREAD_CALL_TARGET, "0.8.30") as slither:
        for detector in (ReentrancyEth, ReentrancyReadBeforeWritten):
            slither.register_detector(detector)
        descriptions = [r["description"] for rs in slither.run_detectors() for r in rs]
    assert [d.split(" (")[0] for d in descriptions] == ["Reentrancy in User.pay(address)"]


RECURSIVE_SELF_CALL = """
pragma solidity 0.8.30;
contract R {
    uint256 private locked = 1;
    uint256 public enterTimes;
    modifier nonReentrant() {
        require(locked == 1);
        locked = 2;
        _;
        locked = 1;
    }
    function unprotectedCall() public {
        enterTimes++;
        if (enterTimes > 1) return;
        this.protectedCall();
    }
    function protectedCall() public nonReentrant {
        enterTimes++;
        if (enterTimes > 1) return;
        this.protectedCall();
    }
}
"""


def test_reentrancy_recursive_self_call_runs_no_other_code(slither_from_solidity_source) -> None:
    """`this.protectedCall()` calls the contract's own code, which makes no external call:
    nothing else can run during it, even when the recursion is summarized"""
    with slither_from_solidity_source(RECURSIVE_SELF_CALL, "0.8.30") as slither:
        for detector in (ReentrancyEth, ReentrancyReadBeforeWritten, ReentrancyBenign):
            slither.register_detector(detector)
        descriptions = [r["description"] for rs in slither.run_detectors() for r in rs]
    assert descriptions == []


UNLOCK_CALLBACK = """
pragma solidity 0.8.30;
interface ICallback { function unlockCallback(bytes calldata data) external returns (bytes memory); }
contract Manager {
    bool unlocked;
    mapping(address => uint256) balances;
    modifier onlyWhenUnlocked() {
        require(unlocked);
        _;
    }
    function unlock(bytes calldata data) external returns (bytes memory result) {
        require(!unlocked);
        unlocked = true;
        result = ICallback(msg.sender).unlockCallback(data);
        unlocked = false;
    }
    function mint(uint256 amount) external onlyWhenUnlocked {
        balances[msg.sender] += amount;
    }
}
"""


def test_reentrancy_lock_released_after_callback(slither_from_solidity_source) -> None:
    """Uniswap v4's unlock: the flag set before the callback is what reentrant calls must
    read, and none can change it, so releasing it after the callback is not stale"""
    with slither_from_solidity_source(UNLOCK_CALLBACK, "0.8.30") as slither:
        for detector in (ReentrancyEth, ReentrancyReadBeforeWritten):
            slither.register_detector(detector)
        descriptions = [r["description"] for rs in slither.run_detectors() for r in rs]
    assert descriptions == []


TRANSIENT_LOCK_HASHED_SLOT = """
pragma solidity 0.8.30;
interface ICallback { function unlockCallback(bytes calldata data) external returns (bytes memory); }
contract M {
    bytes32 constant SLOT = 0xc090fc4683624cfc3884e9d8de5eca132f2d0ec062aff75d43c0465d5ceeab23;
    function isUnlocked() internal view returns (bool u) { assembly { u := tload(SLOT) } }
    function setUnlocked(bool u) internal { assembly { tstore(SLOT, u) } }
    function unlock(bytes calldata data) external returns (bytes memory result) {
        require(!isUnlocked());
        setUnlocked(true);
        result = ICallback(msg.sender).unlockCallback(data);
        setUnlocked(false);
    }
    function credit(address who, uint256 amount) external {
        require(isUnlocked());
        assembly {
            mstore(0, who)
            let slot := keccak256(0, 32)
            tstore(slot, add(tload(slot), amount))
        }
    }
}
"""


def test_reentrancy_transient_lock_with_hashed_slots(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(TRANSIENT_LOCK_HASHED_SLOT, "0.8.30") as slither:
        slither.register_detector(ReentrancyReadBeforeWritten)
        descriptions = [r["description"] for rs in slither.run_detectors() for r in rs]
    assert descriptions == []


DELEGATE_TO_DEPLOYMENT_ARGUMENT = """
pragma solidity 0.8.30;
contract P {
    address internal immutable impl;
    address internal admin;
    constructor(address i) { impl = i; }
    function setAdmin(address a) external { admin = a; }
    function take(address to, uint256 amount) external {
        _delegateCall(impl, abi.encodeWithSelector(this.take.selector, to, amount));
    }
    function run(bytes calldata data) external {
        (bool ok, ) = admin.delegatecall(data);
        require(ok);
    }
    function _delegateCall(address target, bytes memory data) internal returns (bytes memory) {
        (bool ok, bytes memory r) = target.delegatecall(data);
        require(ok);
        return r;
    }
}
"""


def test_controlled_delegatecall_ignores_deployment_arguments(
    slither_from_solidity_source,
) -> None:
    """The deployer chooses the constructor arguments: users cannot control `impl`, but
    anyone can set `admin`"""
    with slither_from_solidity_source(DELEGATE_TO_DEPLOYMENT_ARGUMENT, "0.8.30") as slither:
        slither.register_detector(ControlledDelegateCall)
        descriptions = [r["description"] for rs in slither.run_detectors() for r in rs]
    assert [d.split(" (")[0] for d in descriptions] == ["P.run(bytes)"]


BALANCE_CHECKS = """
pragma solidity 0.8.30;
interface IERC20 { function balanceOf(address a) external view returns (uint256); }
interface IPayer { function pay(uint256 amount) external; }
contract B {
    function mint(IERC20 tk) external {
        uint256 before = tk.balanceOf(address(this));
        IPayer(msg.sender).pay(100);
        require(tk.balanceOf(address(this)) - before >= 100);
    }
    function loop(IERC20[] calldata tks, uint256[] calldata amounts) external {
        for (uint256 i = 0; i < tks.length; i++) {
            require(amounts[i] <= tks[i].balanceOf(address(this)));
            IPayer(msg.sender).pay(amounts[i]);
        }
    }
}
"""


def test_reentrancy_balance_reads_balance_again_each_iteration(
    slither_from_solidity_source,
) -> None:
    """`loop` reads the balance again in each iteration: no value read before the call is
    used after it. `mint` uses the balance it saved before the call."""
    with slither_from_solidity_source(BALANCE_CHECKS, "0.8.30") as slither:
        slither.register_detector(ReentrancyBalance)
        descriptions = [r["description"] for rs in slither.run_detectors() for r in rs]
    assert [d.split(" (")[0] for d in descriptions] == ["Reentrancy in B.mint(IERC20)"]
    assert "stale variable `before`" in descriptions[0]


BATCH_OF_CEI_TRANSFERS = """
pragma solidity 0.8.30;
interface ICompliance { function transferred(address from, address to, uint256 value) external; }
contract T {
    ICompliance immutable compliance;
    mapping(address => uint256) balances;
    constructor(ICompliance c) { compliance = c; }
    function transfer(address to, uint256 value) public {
        uint256 fromBalance = balances[msg.sender];
        require(fromBalance >= value);
        unchecked { balances[msg.sender] = fromBalance - value; }
        balances[to] += value;
        compliance.transferred(msg.sender, to, value);
    }
    function batchTransfer(address[] calldata tos, uint256[] calldata values) external {
        for (uint256 i = 0; i < tos.length; i++) {
            transfer(tos[i], values[i]);
        }
    }
}
"""


def test_reentrancy_loop_of_checks_effects_interactions(slither_from_solidity_source) -> None:
    """The next iteration loads and checks the balance again after the call (OpenZeppelin
    ERC3643.batch*): the reads of the previous iteration do not make its writes stale."""
    with slither_from_solidity_source(BATCH_OF_CEI_TRANSFERS, "0.8.30") as slither:
        slither.register_detector(ReentrancyReadBeforeWritten)
        descriptions = [r["description"] for rs in slither.run_detectors() for r in rs]
    assert descriptions == []


PAYABLE_CONSTRUCTOR = """
pragma solidity 0.8.30;
contract Deployed {
    address owner;
    constructor() payable { owner = msg.sender; }
}
contract Receiving {
    constructor() payable {}
    function deposit() external payable {}
}
"""


def test_locked_ether_ignores_payable_constructor(slither_from_solidity_source) -> None:
    """Only the deployer can send ether to a payable constructor, once: a contract whose only
    payable function is its constructor does not lock ether that others send."""
    with slither_from_solidity_source(PAYABLE_CONSTRUCTOR, "0.8.30") as slither:
        descriptions = _descriptions(slither, LockedEther)
    assert len(descriptions) == 1
    assert "Contract Receiving" in descriptions[0]
    assert "Receiving.deposit()" in descriptions[0]
    assert "constructor" not in descriptions[0]


LIBRARY_MODULE = """
@internal
def double(x: uint256) -> uint256:
    return 2 * x

@internal
def triple(x: uint256) -> uint256:
    return 3 * x
"""

IMPORTING_CONTRACT = """
import library

@internal
def unused() -> uint256:
    return 1

@external
def f(x: uint256) -> uint256:
    return library.double(x)
"""


def test_dead_code_keeps_vyper_module_functions(tmp_path: Path) -> None:
    """The internal functions of an imported Vyper module are its interface to importers:
    only the unused function of the importing contract is dead."""
    if shutil.which("vyper") is None:
        pytest.skip("vyper is not installed")
    (tmp_path / "library.vy").write_text(LIBRARY_MODULE)
    main = tmp_path / "main.vy"
    main.write_text(IMPORTING_CONTRACT)
    descriptions = _descriptions(Slither(str(main)), DeadCode)
    assert [d.split("(")[0] for d in descriptions] == ["main.unused"]


ECRECOVER_VYPER = """
@external
def check(h: bytes32, v: uint256, r: uint256, s: uint256) -> address:
    signer: address = ecrecover(h, v, r, s)
    assert signer != empty(address), "invalid signature"
    return signer
"""


def test_ecrecover_vyper_empty_address_is_a_zero_check(tmp_path: Path) -> None:
    """`empty(address)` is the zero address: comparing the signer with it is a zero check."""
    if shutil.which("vyper") is None:
        pytest.skip("vyper is not installed")
    target = tmp_path / "signer.vy"
    target.write_text(ECRECOVER_VYPER)
    assert _descriptions(Slither(str(target)), Ecrecover) == []


AUGMENTED_WITH_BUILTIN = """
@external
def f(a: uint256, b: uint256, c: uint256) -> uint256:
    x: uint256 = a
    x = unsafe_div(x, c)
    y: uint256 = unsafe_add(unsafe_div(b, c), 1)
    x |= unsafe_mul(b, y)
    return x
"""


def test_write_after_write_vyper_augmented_assignment_reads(tmp_path: Path) -> None:
    """`x |= unsafe_mul(...)` reads x: a builtin without side effects is evaluated in place
    (snekmate's math._mul_div)."""
    if shutil.which("vyper") is None:
        pytest.skip("vyper is not installed")
    target = tmp_path / "aug.vy"
    target.write_text(AUGMENTED_WITH_BUILTIN)
    assert _descriptions(Slither(str(target)), WriteAfterWrite) == []


TIMESTAMP_FIELDS = """
pragma solidity 0.8.30;
contract T {
    struct Reserve { uint16 id; uint40 updated; }
    mapping(address => Reserve) reserves;
    mapping(uint256 => address) list;
    uint256 deadline;
    function touch(address a) external { reserves[a].updated = uint40(block.timestamp); }
    function listed(address a) external view {
        require(reserves[a].id != 0 || list[0] == a, "not listed");
    }
    function expired() external view {
        require(block.timestamp > deadline, "early");
    }
    function stale(address a) external view {
        require(reserves[a].updated < 100 || list[0] == a, "stale");
    }
}
"""


def test_timestamp_judges_compared_values(slither_from_solidity_source) -> None:
    """A require reading a field of a mapping a timestamp is stored in elsewhere does not use
    the timestamp: the comparisons and the condition decide, not every variable read (the
    stored timestamp itself is compared in `stale`)"""
    from slither.detectors.operations.block_timestamp import Timestamp

    with slither_from_solidity_source(TIMESTAMP_FIELDS, "0.8.30") as slither:
        descriptions = _descriptions(slither, Timestamp)
    assert sorted(d.split("(")[0] for d in descriptions) == ["T.expired", "T.stale"]


TIMESTAMP_LENGTHS = """
pragma solidity 0.8.30;
contract V {
    struct P { uint256 t; uint256 n; }
    uint256[] times;
    P[] ps;
    function addTime() external { times.push(block.timestamp); }
    function addP() external { ps.push(P(block.timestamp, 0)); }
    function lenTimes(uint256 i) external view { require(i < times.length); }
    function lenPs(uint256 i) external view { require(i < ps.length); }
    function fieldN(uint256 i) external view { require(ps[i].n > 3); }
    function fieldT(uint256 i) external view { require(ps[i].t > 3); }
}
"""


def test_timestamp_not_in_lengths_nor_other_fields(slither_from_solidity_source) -> None:
    """crytic/slither#1436: pushing timestamps does not make the length depend on them, and a
    pushed struct literal keeps its fields apart."""
    from slither.detectors.operations.block_timestamp import Timestamp

    with slither_from_solidity_source(TIMESTAMP_LENGTHS, "0.8.30") as slither:
        descriptions = _descriptions(slither, Timestamp)
    assert [d.split("(")[0] for d in descriptions] == ["V.fieldT"]


TIMESTAMP_CALL_SITES = """
pragma solidity 0.8.30;
contract C {
    bool enabled;
    function _isZero(uint256 v) internal view returns (bool) { return enabled && v == 0; }
    // Pure: an arithmetic helper, whose callers decide with its result
    function _isOne(uint256 v) internal pure returns (bool) { return v == 1; }
    function one() external view returns (bool) { return _isOne(block.timestamp); }
    function _expired(uint256 deadline) internal view returns (bool) {
        return deadline < block.timestamp;
    }
    function withNow() external view returns (bool) { return _isZero(block.timestamp); }
    function withInput(uint256 x) external view returns (bool) { return _isZero(x); }
    function check(uint256 d) external view returns (bool) { return _expired(d); }
}
"""


def test_timestamp_reports_the_call_site_passing_it(slither_from_solidity_source) -> None:
    """crytic/slither#2425: a comparison of a parameter is judged in its function, whatever
    its callers pass; it is reported there with the call sites passing the timestamp."""
    from slither.detectors.operations.block_timestamp import Timestamp
    from slither.detectors.statements.incorrect_strict_equality import IncorrectStrictEquality

    with slither_from_solidity_source(TIMESTAMP_CALL_SITES, "0.8.30") as slither:
        timestamp = _descriptions(slither, Timestamp)
        equality = _descriptions(slither, IncorrectStrictEquality)
    assert sorted(d.split("(")[0] for d in timestamp) == ["C._expired", "C._isZero"]
    assert [d.split("(")[0] for d in equality] == ["C._isZero"]
    (is_zero,) = [d for d in timestamp if d.startswith("C._isZero")]
    assert "timestamp-dependent argument passed at _isZero(block.timestamp)" in is_zero
    assert "_isZero(x)" not in is_zero
    assert "tainted argument passed at _isZero(block.timestamp)" in equality[0]


TIMESTAMP_OVERRIDE = """
pragma solidity 0.8.30;
contract Base {
    function clock() internal view virtual returns (uint256) { return block.number; }
    uint256 latest;
    function _isLatest(uint256 key) internal view returns (bool) { return key == latest; }
    function push() external view returns (bool) { return _isLatest(clock()); }
}
contract TimestampClock is Base {
    function clock() internal view override returns (uint256) { return block.timestamp; }
}
contract OtherTimestampClock is Base {
    function clock() internal view override returns (uint256) { return block.timestamp; }
}
"""


def test_timestamp_call_site_in_inherited_copy(slither_from_solidity_source) -> None:
    """A call site sees the timestamp only in the copies of push whose clock() returns it:
    the comparison is reported once, with that call site listed once."""
    from slither.detectors.operations.block_timestamp import Timestamp

    with slither_from_solidity_source(TIMESTAMP_OVERRIDE, "0.8.30") as slither:
        descriptions = _descriptions(slither, Timestamp)
    assert [d.split("(")[0] for d in descriptions] == ["Base._isLatest"]
    assert descriptions[0].count("argument passed at _isLatest(clock())") == 1


TIMESTAMP_LIBRARY_CHAIN = """
pragma solidity 0.8.30;
library Checkpoints {
    struct Trace { uint48[] keys; }
    function push(Trace storage self, uint48 key) internal returns (bool) {
        return _insert(self.keys, key);
    }
    function _insert(uint48[] storage keys, uint48 key) private returns (bool) {
        uint256 len = keys.length;
        if (len > 0 && keys[len - 1] == key) { return false; }
        keys.push(key);
        return true;
    }
}
abstract contract Votes {
    using Checkpoints for Checkpoints.Trace;
    Checkpoints.Trace store;
    function clock() public view virtual returns (uint48) { return uint48(block.number); }
    function _push() internal returns (bool) { return store.push(clock()); }
    function touch() external returns (bool) { return _push(); }
}
contract TimestampVotes is Votes {
    function clock() public view override returns (uint48) { return uint48(block.timestamp); }
}
"""


def test_timestamp_call_site_through_library_calls(slither_from_solidity_source) -> None:
    """The key compared in a library's private function comes from a library call's argument:
    the comparison lists the call site passing clock(), through the library's internal call."""
    from slither.detectors.operations.block_timestamp import Timestamp

    with slither_from_solidity_source(TIMESTAMP_LIBRARY_CHAIN, "0.8.30") as slither:
        descriptions = _descriptions(slither, Timestamp)
    assert [d.split("(")[0] for d in descriptions] == ["Checkpoints._insert"]
    assert "passed at store.push(clock())" in descriptions[0]


TIMESTAMP_RANGE_CHECKS = """
pragma solidity 0.8.30;
library SafeCast {
    function toUint48(uint256 value) internal pure returns (uint48) {
        if (value > type(uint48).max) { revert(); }
        return uint48(value);
    }
    function toInt64(int256 value) internal pure returns (int64 d) {
        d = int64(value);
        if (d != value) { revert(); }
    }
}
contract C {
    uint48 deadline;
    function f() external view returns (bool) {
        uint48 t = SafeCast.toUint48(block.timestamp);
        return t > deadline || block.timestamp < 2**32 - 1;
    }
    function g() external view returns (int64) {
        return SafeCast.toInt64(int256(block.timestamp));
    }
}
"""


def test_timestamp_skips_range_checks(slither_from_solidity_source) -> None:
    """Whether a timestamp fits a type (a type's bound, or the value's own conversion) is not a
    decision on the time: only `t > deadline` is reported."""
    from slither.detectors.operations.block_timestamp import Timestamp

    with slither_from_solidity_source(TIMESTAMP_RANGE_CHECKS, "0.8.30") as slither:
        descriptions = _descriptions(slither, Timestamp)
    assert [d.split("(")[0] for d in descriptions] == ["C.f"]
    # One comparison: the node of `t > deadline` (printed as the whole `||` expression)
    assert descriptions[0].count("\n\t- ") == 1
    assert "t > deadline" in descriptions[0]


STORAGE_ARGUMENT_PATH = """
pragma solidity 0.8.30;
library Ck {
    struct Trace { uint256[] keys; }
    function isEmpty(Trace storage self) internal view returns (bool) {
        return self.keys.length == 0;
    }
    function isLatest(Trace storage self, uint256 key) internal view returns (bool) {
        return self.keys[self.keys.length - 1] == key;
    }
}
contract V {
    using Ck for Ck.Trace;
    Ck.Trace t;
    function push() external { t.keys.push(block.timestamp); }
    function empty() external view returns (bool) { return t.isEmpty(); }
    function pushThenCheck() external returns (bool) {
        t.keys.push(block.timestamp);
        return t.isEmpty();
    }
    function latest(uint256 key) external view returns (bool) { return t.isLatest(key); }
}
"""


def test_call_site_reads_only_the_compared_path(slither_from_solidity_source) -> None:
    """A storage argument taints a callee's comparison only through the path the callee
    compares: the length of `t.keys` does not depend on the timestamps pushed into it, its
    elements do."""
    from slither.detectors.operations.block_timestamp import Timestamp

    with slither_from_solidity_source(STORAGE_ARGUMENT_PATH, "0.8.30") as slither:
        descriptions = _descriptions(slither, Timestamp)
    assert [d.split("(")[0] for d in descriptions] == ["Ck.isLatest"]
    assert "passed at t.isLatest(key)" in descriptions[0]


EXTERNAL_CALL_RESULTS = """
pragma solidity 0.8.30;
interface IToken {
    function transfer(address to, uint256 amount) external returns (bool);
    function nonce(uint256 key) external view returns (uint256);
    function schedule(uint256 when) external returns (uint256);
}
contract R {
    IToken token;
    uint256 scheduled;
    // The stored result of a call sent the timestamp does not depend on it either
    function plan() external { scheduled = token.schedule(block.timestamp + 1 days); }
    function matches(uint256 id) external view returns (bool) {
        return scheduled == token.nonce(id);
    }
    function pay(address to) external {
        bool ok = token.transfer(to, block.timestamp);
        require(ok == true);
    }
    function check(uint256 id) external view returns (bool) {
        return token.nonce(block.timestamp) == id;
    }
    function safeTransfer(address t, uint256 amount) internal {
        assembly {
            mstore(0x00, 0xa9059cbb)
            mstore(0x20, amount)
            let ok := call(gas(), t, 0, 0x1c, 0x44, 0x00, 0x20)
            if iszero(and(ok, eq(mload(0x00), 1))) { revert(0, 0) }
        }
    }
    function payStamp() external { safeTransfer(address(token), block.timestamp); }
    function direct() external view returns (bool) { return block.timestamp == 5; }
}
"""


def test_external_call_results_do_not_carry_their_arguments(slither_from_solidity_source) -> None:
    """A call's success flag, result and returndata do not decide on the amount it is sent:
    only the comparison reading the timestamp itself is reported."""
    from slither.detectors.operations.block_timestamp import Timestamp
    from slither.detectors.statements.incorrect_strict_equality import IncorrectStrictEquality

    with slither_from_solidity_source(EXTERNAL_CALL_RESULTS, "0.8.30") as slither:
        timestamp = _descriptions(slither, Timestamp)
        equality = _descriptions(slither, IncorrectStrictEquality)
    assert [d.split("(")[0] for d in timestamp] == ["R.direct"]
    assert [d.split("(")[0] for d in equality] == ["R.direct"]


CREATE_WITH_VALUE = """
# pragma version ^0.4.0
@external
@payable
def deploy(code: Bytes[1024], salt: bytes32) -> address:
    return raw_create(code, value=msg.value, salt=salt)

@external
@payable
def copy(target: address) -> address:
    return create_copy_of(target, value=msg.value)
"""


def test_locked_ether_sees_value_of_vyper_creations(slither_from_vyper_source) -> None:
    """The value= of raw_create and create_copy_of sends ether (the frontend dropped it, like
    snekmate's create mocks show)."""
    with slither_from_vyper_source(CREATE_WITH_VALUE) as slither:
        assert _descriptions(slither, LockedEther) == []


CHEATCODE_CALLS = """
pragma solidity 0.8.30;
interface Vm { function label(address a, string calldata n) external; }
contract Base {
    address internal constant VM_ADDRESS = address(uint160(uint256(keccak256("hevm cheat code"))));
    Vm internal constant vm = Vm(VM_ADDRESS);
}
contract T is Base {
    uint256 x;
    function f() public {
        uint256 y = x;
        vm.label(address(this), "t");
        x = y + 1;
    }
    function g() public { x = 0; }
}
"""


def test_reentrancy_cheatcode_calls_do_not_reenter(slither_from_solidity_source) -> None:
    """The Foundry/HEVM cheatcodes run in the test environment, not in a contract: a call to
    them cannot call back."""
    with slither_from_solidity_source(CHEATCODE_CALLS, "0.8.30") as slither:
        slither.register_detector(ReentrancyReadBeforeWritten)
        descriptions = [r["description"] for rs in slither.run_detectors() for r in rs]
    assert descriptions == []


DIVIDE_BEFORE_MULTIPLY = """
pragma solidity 0.8.28;
contract DM {
    uint256 total;
    function siblings(uint256 a, uint256 b, bool c) external pure returns (uint256 x) {
        if (c) { x = x * 2; } else { x = a / b; }
    }
    function loopCarried(uint256 a, uint256 b) external pure returns (uint256 y) {
        uint256 x = 1;
        for (uint256 i = 0; i < 3; i++) { y = x * 2; x = a / b; }
    }
    function overwritten(uint256 a, uint256 b, bool c) external pure returns (uint256) {
        uint256 x = a / b;
        if (c) { x = 3; } else { x = 4; }
        return x * 2;
    }
    function merged(uint256 a, uint256 b, bool c) external pure returns (uint256) {
        uint256 x = a / b;
        if (c) { x = 3; }
        return x * 2;
    }
    function acrossCall(uint256 a, uint256 b) external returns (uint256) {
        total = a / b;
        touch();
        return total * 2;
    }
    function touch() public { total += 1; }
}
"""


def test_divide_before_multiply_follows_the_division_reaching_the_multiplication(
    slither_from_solidity_source,
) -> None:
    """The multiplication reads a division result where one reaches it: not from a sibling
    branch, but from the previous iteration of a loop, through a merge, and across a call
    that may leave the state variable as it was."""
    from slither.detectors.statements.divide_before_multiply import DivideBeforeMultiply

    with slither_from_solidity_source(DIVIDE_BEFORE_MULTIPLY, "0.8.28") as slither:
        descriptions = _descriptions(slither, DivideBeforeMultiply)
    reported = sorted(d.split("(")[0] for d in descriptions)
    assert reported == ["DM.acrossCall", "DM.loopCarried", "DM.merged"]


EVALUATION_ORDER_IN_BASE = """
pragma solidity 0.8.19;
abstract contract Base {
    uint256 total;
    function bump() internal returns (uint256) { total += 1; return 1; }
    function f() external returns (uint256) { return bump() + total; }
}
contract Derived is Base {}
"""


def test_evaluation_order_checks_functions_declared_in_a_base(
    slither_from_solidity_source,
) -> None:
    """Base.f is declared only in a contract that is not most derived"""
    with slither_from_solidity_source(EVALUATION_ORDER_IN_BASE, "0.8.19") as slither:
        descriptions = _descriptions(slither, EvaluationOrder)
    assert [d.split(" ")[0] for d in descriptions] == ["Base.f()"]
