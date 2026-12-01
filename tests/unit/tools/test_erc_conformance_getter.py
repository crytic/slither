"""slither-check-erc on public state variable getters matching ERC functions."""

from collections import defaultdict
from typing import Any

from slither.tools.erc_conformance.erc.ercs import generic_erc_checks
from slither.utils.erc import ERC20, ERC20_EVENTS, ERC4626, ERC4626_EVENTS

SOURCE = """
pragma solidity 0.8.19;
contract T {
    // getter approve(address,uint256) returns (bool), like ERC20's approve, which emits Approval
    mapping(address => mapping(uint256 => bool)) public approve;
}
"""


def test_state_variable_getter_with_expected_event(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as sl:
        contract = sl.get_contract_from_name("T")[0]
        ret: dict[str, list[dict[str, Any]]] = defaultdict(list)
        generic_erc_checks(contract, ERC20, ERC20_EVENTS, ret)
        # The getter cannot emit Approval: reported as missing instead of crashing
        missing = [r["additional_fields"]["missing_event"] for r in ret["missing_event_emmited"]]
        assert "Approval(address,address,uint256)" in missing


VAULT = """
pragma solidity 0.8.19;
interface IERC20 { function balanceOf(address) external view returns (uint256); }
contract Vault {
    IERC20 public immutable asset;
    constructor(IERC20 a) { asset = a; }
}
"""


def test_contract_typed_getter_returns_an_address(slither_from_solidity_source) -> None:
    """crytic/slither#2095: an ERC-4626 asset() typed as a token contract is an address in the
    ABI, so its return type is correct"""
    with slither_from_solidity_source(VAULT) as sl:
        contract = sl.get_contract_from_name("Vault")[0]
        ret: dict[str, list[dict[str, Any]]] = defaultdict(list)
        generic_erc_checks(contract, ERC4626, ERC4626_EVENTS, ret)
        incorrect = [r["description"] for r in ret["incorrect_return_type"]]
        assert not any("asset()" in description for description in incorrect)
        missing = [r["additional_fields"]["function"] for r in ret["missing_function"]]
        assert "asset()" not in missing
