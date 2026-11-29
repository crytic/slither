"""Slither's output does not depend on object hashes: two runs with different hash seeds
print byte-identical JSON."""

import os
import subprocess
import sys
from pathlib import Path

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
    ]
)


def _run(target: Path, solc: str, seed: str, out: Path) -> bytes:
    env = {**os.environ, "PYTHONHASHSEED": seed}
    command = [sys.executable, "-m", "slither", str(target), "--solc", solc]
    command += ["--detect", DETECTORS, "--json", str(out)]
    subprocess.run(command, env=env, cwd=target.parent, capture_output=True, check=False)
    return out.read_bytes()


def test_json_output_is_independent_of_hash_seed(tmp_path: Path, solc_binary_path) -> None:
    target = tmp_path / "vault.sol"
    target.write_text(SOURCE)
    solc = solc_binary_path("0.8.30")
    first = _run(target, solc, "1", tmp_path / "first.json")
    second = _run(target, solc, "2", tmp_path / "second.json")
    assert b'"success": true' in first
    assert first == second
