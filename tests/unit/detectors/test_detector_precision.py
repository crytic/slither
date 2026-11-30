"""Regression tests for false positives and false negatives of detectors."""

import shutil
from pathlib import Path

import pytest

from slither import Slither
from slither.detectors.functions.dead_code import DeadCode

from slither.detectors.reentrancy.reentrancy_benign import ReentrancyBenign
from slither.detectors.reentrancy.reentrancy_eth import ReentrancyEth
from slither.detectors.reentrancy.reentrancy_no_gas import ReentrancyNoGas
from slither.detectors.reentrancy.reentrancy_read_before_write import ReentrancyReadBeforeWritten
from slither.detectors.statements.boolean_constant_misuse import BooleanConstantMisuse
from slither.detectors.statements.controlled_delegatecall import ControlledDelegateCall
from slither.detectors.statements.ecrecover import Ecrecover
from slither.detectors.statements.type_based_tautology import TypeBasedTautology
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


UNINITIALIZED_FIELDS = """
pragma solidity 0.8.30;
contract U {
    struct S { uint x; uint y; }
    function writeOnly() external pure returns (uint) { S memory s; s.x = 1; return s.x; }
    function readOther() external pure returns (uint) { S memory s; s.x = s.y + 1; return s.x; }
    function compound() external pure returns (uint) { S memory s; s.x += 1; return s.x; }
    function element() external pure returns (uint) {
        uint[3] memory a;
        a[0] = a[1] + 1;
        return a[0];
    }
}
"""


def test_uninitialized_local_field_write_reading_the_struct(slither_from_solidity_source) -> None:
    """Writing a field does not use the struct, but reading another field (or the same one,
    in a compound assignment) in the same statement does."""
    with slither_from_solidity_source(UNINITIALIZED_FIELDS, "0.8.30") as slither:
        descriptions = _descriptions(slither, UninitializedLocalVars)
    reported = sorted(d.split(" ")[0] for d in descriptions)
    assert reported == ["U.compound().s", "U.element().a", "U.readOther().s"]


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
