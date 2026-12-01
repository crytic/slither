"""Slither's output does not depend on object hashes: two runs with different hash seeds
print byte-identical JSON."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SOURCE = """
pragma solidity 0.8.30;
interface IHook { function hook(uint256 amount) external; }
interface IToken { function transfer(address to, uint256 amount) external returns (bool); }
library Math {
    function add(uint256 a, uint256 b) internal pure returns (uint256) { return a + b; }
}
contract Base {
    event Moved(address indexed who, uint256 amount);
    mapping(address => uint256) internal balances;
    mapping(address => uint256) internal shares;
    uint256 internal total;
    uint256 internal fees;
    IHook internal hookTarget;
    function _credit(address who, uint256 amount) internal {
        balances[who] = Math.add(balances[who], amount);
        total = Math.add(total, amount);
        emit Moved(who, amount);
    }
    function _debit(address who, uint256 amount) internal {
        balances[who] -= amount;
        total -= amount;
        fees += 1;
        emit Moved(who, amount);
    }
    function _notify(uint256 amount) internal {
        hookTarget.hook(amount);
        IHook(msg.sender).hook(amount);
    }
}
contract Vault is Base {
    modifier receiver() {
        uint256 s = uint256(bytes32(msg.sig)) >> 224;
        if (s == 1) { assembly { mstore(0x20, s) return(0x3c, 0x20) } }
        assembly { if eq(s, 2) { mstore(0x20, s) return(0x3c, 0x20) } }
        _;
    }
    function setHook(IHook h) external { hookTarget = h; }
    function deposit() external payable {
        _notify(msg.value);
        _credit(msg.sender, msg.value);
        shares[msg.sender] = balances[msg.sender] / 2;
    }
    function withdraw(uint256 amount) external {
        require(balances[msg.sender] >= amount);
        _notify(amount);
        (bool ok, ) = msg.sender.call{value: amount}("");
        require(ok);
        _debit(msg.sender, amount);
        shares[msg.sender] = balances[msg.sender] / 2;
    }
    function sweep(IToken token, address to) external {
        uint256 amount = fees + total;
        token.transfer(to, amount);
        _notify(amount);
        fees = 0;
        _debit(to, 0);
    }
    fallback() external payable receiver {}
    receive() external payable {}
}
"""

# One node calls several functions, whose nodes have the same ids: ordering the report's
# node chains by node id alone left them in the order of a set of accesses, whose hash
# includes the field names (str hashes change with the seed). The function is reported once
# per inheriting contract; identical findings are merged, so the order also decided how many
# findings were printed (Aave Pool.flashLoan).
TIED_NODE_IDS = """
pragma solidity 0.8.30;
interface IHook { function hook() external; }
contract Base {
    struct S { uint256 a; uint256 b; uint256 c; uint256 d; }
    S internal s;
    function _a() internal returns (uint256) { s.a = s.a + 1; return 1; }
    function _b() internal returns (uint256) { s.b = s.b + 1; return 1; }
    function _c() internal returns (uint256) { s.c = s.c + 1; return 1; }
    function _d() internal returns (uint256) { s.d = s.d + 1; return 1; }
    function run(IHook h) external returns (uint256) {
        uint256 before = s.a + s.b + s.c + s.d;
        h.hook();
        return before + _a() + _b() + _c() + _d();
    }
}
contract Left is Base {}
contract Right is Base {}
"""

# Other users' overloads of setPrice order pay(): the writers were ordered by name alone, so
# the overloads came out in the order of a set of functions, and the copies of pay()
# reported per inheriting contract were merged only when their lists matched (Aave: 8936 or
# 8937 findings)
OVERLOADED_WRITERS = """
pragma solidity 0.8.30;
contract Base {
    uint256 internal price;
    function setPrice(uint256 p) external { price = p; }
    function setPrice(uint256 p, bool up) external { price = up ? p + 1 : p; }
    function setPrice(uint256 p, uint256 q) external { price = p + q; }
    function setPrice(address, uint256 p) external { price = p * 2; }
    function pay() external { payable(msg.sender).transfer(price); }
}
contract Left is Base {}
contract Right is Base {}
"""

# Taint flows: several writers of the same slot and several callers passing a tainted
# argument; the one printed is chosen by source location
FLOWS = """
pragma solidity 0.8.30;
contract Base {
    uint256 internal deadline;
    address internal target;
    function _now() internal view returns (uint256) { return block.timestamp; }
    function extend(uint256 d) external { deadline = _now() + d; }
    function extendTwice(uint256 d) external { deadline = _now() + 2 * d; }
    function setTarget(address t) external { target = t; }
    function setTargetFrom(bytes calldata data) external { target = abi.decode(data, (address)); }
    function _gate(uint256 at) internal view returns (bool) { return at > deadline; }
    function a() external view returns (bool) { return _gate(block.timestamp); }
    function b() external view returns (bool) { return _gate(block.timestamp + 1); }
    function run() external { (bool ok, ) = target.delegatecall(""); require(ok); }
    function lucky() external view returns (uint256) { return deadline % 10; }
}
contract Left is Base {}
contract Right is Base {}
"""

# Copies of one call site (delegate, inherited by A, B and C) tie on source location, and each
# reaches its own override of clock(): the flow printed went through the copy first in the
# order of objects hashed by address (OpenZeppelin Checkpoints._insert: which mock's clock()
# was shown changed with the allocator)
TIED_CALL_SITES = """
pragma solidity 0.8.30;
library Points {
    struct P { uint48 key; uint208 value; }
    function push(P[] storage self, uint48 key, uint208 value) internal {
        uint256 n = self.length;
        if (n > 0) {
            P storage last = self[n - 1];
            require(last.key <= key);
            if (last.key == key) { last.value = value; return; }
        }
        self.push(P(key, value));
    }
}
contract Votes {
    using Points for Points.P[];
    mapping(address => Points.P[]) internal points;
    function clock() public view virtual returns (uint48) { return uint48(block.number); }
    function delegate(address to) external { points[msg.sender].push(clock(), uint208(uint160(to))); }
}
contract A is Votes {
    function clock() public view override returns (uint48) { return uint48(block.timestamp); }
}
contract B is Votes {
    function clock() public view override returns (uint48) { return uint48(block.timestamp + 1); }
}
contract C is Votes {
    function clock() public view override returns (uint48) { return uint48(block.timestamp * 2); }
}
"""

DETECTORS = ",".join(
    [
        "reentrancy-eth",
        "reentrancy-no-eth",
        "reentrancy-benign",
        "reentrancy-events",
        "reentrancy-unlimited-gas",
        "transaction-order-dependence",
        "incorrect-return",
        "arbitrary-send-eth",
        "timestamp",
        "incorrect-equality",
        "controlled-delegatecall",
        "missing-zero-check",
        "weak-prng",
    ]
)


def _run(
    target: Path, solc: str, seed: str, out: Path, allocator: str = "", padding: int = 0
) -> bytes:
    """Run Slither on target with the hash seed; allocator (PYTHONMALLOC) and padding (objects
    allocated first) move the addresses of the objects Slither creates."""
    env = {**os.environ, "PYTHONHASHSEED": seed}
    if allocator:
        env["PYTHONMALLOC"] = allocator
    arguments = [str(target), "--solc", solc, "--detect", DETECTORS, "--json", str(out)]
    script = (
        f"import runpy, sys; padding = [object() for _ in range({padding})]; "
        f"sys.argv = ['slither', *{arguments!r}]; runpy.run_module('slither', run_name='__main__')"
    )
    command = [sys.executable, "-c", script]
    subprocess.run(command, env=env, cwd=target.parent, capture_output=True, check=False)
    return out.read_bytes()


@pytest.mark.parametrize(
    "source",
    [SOURCE, TIED_NODE_IDS, OVERLOADED_WRITERS, FLOWS],
    ids=["vault", "tied-node-ids", "overloaded-writers", "flows"],
)
def test_json_output_is_independent_of_hash_seed(
    tmp_path: Path, solc_binary_path, source: str
) -> None:
    target = tmp_path / "target.sol"
    target.write_text(source)
    solc = solc_binary_path("0.8.30")
    outputs = {_run(target, solc, seed, tmp_path / f"{seed}.json") for seed in ("1", "2", "3", "4")}
    assert all(b'"success": true' in output for output in outputs)
    assert len(outputs) == 1
    if source is FLOWS:
        assert b'"flow_kind"' in next(iter(outputs))


@pytest.mark.parametrize(
    "source",
    [SOURCE, TIED_NODE_IDS, OVERLOADED_WRITERS, FLOWS, TIED_CALL_SITES],
    ids=["vault", "tied-node-ids", "overloaded-writers", "flows", "tied-call-sites"],
)
def test_json_output_is_independent_of_addresses(
    tmp_path: Path, solc_binary_path, source: str
) -> None:
    """Objects hashed by identity are ordered by their address: the allocator moves them"""
    target = tmp_path / "target.sol"
    target.write_text(source)
    solc = solc_binary_path("0.8.30")
    runs = [(a, p) for a in ("", "malloc", "pymalloc_debug") for p in (0, 1001, 100003)]
    outputs = {
        _run(target, solc, "0", tmp_path / f"{a or 'default'}-{p}.json", a, p) for a, p in runs
    }
    assert all(b'"success": true' in output for output in outputs)
    assert len(outputs) == 1


# Every detector, registered in an order shuffled by the seed (0: by name), on the target;
# prints each detector's results as JSON, keyed and sorted by detector name
ALL_DETECTORS_SCRIPT = """
import inspect, json, random, sys
padding = [object() for _ in range({padding})]
from slither import Slither
from slither.detectors import all_detectors
from slither.detectors.abstract_detector import AbstractDetector
detectors = sorted(
    (d for _, d in inspect.getmembers(all_detectors, inspect.isclass)
     if issubclass(d, AbstractDetector)),
    key=lambda d: d.ARGUMENT,
)
if {order}:
    random.Random({order}).shuffle(detectors)
slither = Slither({target!r}, solc={solc!r})
for detector in detectors:
    slither.register_detector(detector)
results = dict(zip((d.ARGUMENT for d in slither.detectors), slither.run_detectors()))
print(json.dumps({{k: results[k] for k in sorted(results)}}, sort_keys=True))
"""


def _run_all_detectors(
    target: Path, solc: str, order: int, allocator: str = "", padding: int = 0
) -> str:
    env = {**os.environ, "PYTHONHASHSEED": "0"}
    if allocator:
        env["PYTHONMALLOC"] = allocator
    script = ALL_DETECTORS_SCRIPT.format(
        padding=padding, order=order, target=str(target), solc=solc
    )
    done = subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        cwd=target.parent,
        capture_output=True,
        check=True,
        text=True,
    )
    return done.stdout


@pytest.mark.parametrize(
    "source",
    [SOURCE, FLOWS, TIED_CALL_SITES],
    ids=["vault", "flows", "tied-call-sites"],
)
def test_results_are_independent_of_detector_order(
    tmp_path: Path, solc_binary_path, source: str
) -> None:
    """Every detector in one run: what an earlier detector computes (the analyses are lazy,
    their caches shared) must not change a later one's results, whatever the order and the
    addresses"""
    target = tmp_path / "target.sol"
    target.write_text(source)
    solc = solc_binary_path("0.8.30")
    runs = [(0, "", 0), (7, "malloc", 0), (13, "", 1001), (29, "pymalloc_debug", 100003)]
    outputs = {_run_all_detectors(target, solc, *run) for run in runs}
    assert len(outputs) == 1
    assert '"timestamp": [' in next(iter(outputs))
