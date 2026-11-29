"""Reentrancy hazards computed on compiled contracts.

The hazards themselves are annotated in tests/unit/analyses/ui/reentrancy/.
"""

from collections.abc import Callable
from contextlib import AbstractContextManager

from slither import Slither
from slither.analyses.access_path import Const
from slither.analyses.reentrancy.effects import EffectSummaries
from slither.analyses.reentrancy.hazards import ContractReentrancy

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
