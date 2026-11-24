"""Reentrancy hazards computed on compiled contracts."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither
from slither.analyses.access_path import Const
from slither.analyses.reentrancy.effects import EffectSummaries
from slither.analyses.reentrancy.hazards import ContractReentrancy, reentrancy_hazards

SlitherFromSource = Callable[..., AbstractContextManager[Slither]]

GUARDED = """
pragma solidity 0.8.19;
contract Vault {
    uint256 private constant ENTERED = 2;
    uint256 private status = 1;
    mapping(address => uint256) balances;

    modifier nonReentrant() {
        require(status != ENTERED);
        status = ENTERED;
        _;
        status = 1;
    }

    function withdraw() external nonReentrant {
        uint256 amount = balances[msg.sender];
        (bool ok, ) = msg.sender.call{value: amount}("");
        require(ok);
        balances[msg.sender] = 0;
    }

    function deposit() external payable {
        balances[msg.sender] += msg.value;
    }
}
"""

CHAINED = """
pragma solidity 0.8.19;
contract Exchange {
    mapping(address => uint256) tokens;
    mapping(address => uint256) credit;

    function cashOut() external {
        uint256 c = credit[msg.sender];
        uint256 t = tokens[msg.sender];
        if (c > 0 && t > 0) {
            credit[msg.sender] = 0;
            (bool ok, ) = msg.sender.call{value: c + t}("");
            require(ok);
            tokens[msg.sender] = 0;
        }
    }

    function addCredit(uint256 amount) external {
        credit[msg.sender] += amount;
    }
}
"""


def _single_contract(slither: Slither) -> ContractReentrancy:
    contract = slither.contracts[0]
    return ContractReentrancy(contract)


def test_the_lock_holds_during_the_call(slither_from_solidity_source: SlitherFromSource) -> None:
    with slither_from_solidity_source(GUARDED) as slither:
        vault = slither.contracts[0]
        withdraw = vault.get_function_from_signature("withdraw()")
        assert withdraw is not None
        state = EffectSummaries().entry_summary(withdraw, {})
        (info,) = [i for i in state.calls.values() if i.flags.callback]
        assert Const(2) in info.facts_at.values()
        analysis = _single_contract(slither)
        _, reentries = analysis.closure(info.facts_at)
        assert {r.function.name for r in reentries} == {"deposit"}


def test_deposit_reentered_during_withdraw_is_lost(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    with slither_from_solidity_source(GUARDED) as slither:
        hazards = reentrancy_hazards(slither.compilation_units[0])
        stale = {
            (function.name, str(access.path))
            for function, by_call in hazards.items()
            for hazard in by_call.values()
            for access in hazard.stale_writes
        }
        assert stale == {("withdraw", "Vault.balances[msg.sender]")}


def test_reentrant_calls_can_unlock_each_other(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    """cashOut cleared credit before the call: reentering addCredit first re-enables it."""
    with slither_from_solidity_source(CHAINED) as slither:
        hazards = reentrancy_hazards(slither.compilation_units[0])
        cash_out = [f for f in hazards if f.name == "cashOut"]
        assert cash_out
        (hazard,) = [h for h in hazards[cash_out[0]].values() if h.stale_writes]
        targets = {t.name for targets in hazard.stale_writes.values() for t in targets}
        assert "cashOut" in targets


CHECKED_THROUGH_GETTER = """
pragma solidity 0.8.19;
contract Vault {
    mapping(address => uint256) balances;
    uint256 total;

    function _total() internal view returns (uint256) {
        return total;
    }

    function withdraw() external {
        uint256 before = _total();
        uint256 amount = balances[msg.sender];
        (bool ok, ) = msg.sender.call{value: amount}("");
        require(ok);
        require(_total() == before);
        balances[msg.sender] = 0;
        total = before - amount;
    }

    function set(uint256 x) external {
        total = x;
        balances[msg.sender] = x;
    }
}
"""

SELF_CALL_LOCK = """
pragma solidity 0.8.19;
contract Vault {
    mapping(address => uint256) balances;
    mapping(address => bool) locked;
    address owner = address(this);

    function lock() external {
        require(msg.sender == owner);
        locked[msg.sender] = true;
    }

    function withdraw() external {
        require(!locked[msg.sender]);
        this.lock();
        uint256 amount = balances[msg.sender];
        (bool ok, ) = msg.sender.call{value: amount}("");
        require(ok);
        balances[msg.sender] = 0;
    }
}
"""


def _stale_writes(slither: Slither) -> set[tuple[str, str]]:
    hazards = reentrancy_hazards(slither.compilation_units[0])
    return {
        (function.name, str(access.path))
        for function, by_call in hazards.items()
        for hazard in by_call.values()
        for access in hazard.stale_writes
    }


def test_a_slot_checked_unchanged_through_a_getter_is_verified(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    """A value a callee reads from storage carries the caller's calls made before it.

    withdraw reverts unless total is unchanged since before the call, so set cannot be
    reentered, as when total is read directly.
    """
    with slither_from_solidity_source(CHECKED_THROUGH_GETTER) as slither:
        assert _stale_writes(slither) == set()


def test_a_call_to_this_runs_with_this_as_msg_sender(
    slither_from_solidity_source: SlitherFromSource,
) -> None:
    """this.lock() locks the contract's own address, not the caller's: withdraw can be
    reentered by the same caller."""
    with slither_from_solidity_source(SELF_CALL_LOCK) as slither:
        assert _stale_writes(slither) == {("withdraw", "Vault.balances[msg.sender]")}
