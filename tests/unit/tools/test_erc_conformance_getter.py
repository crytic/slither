"""slither-check-erc on a public state variable getter matching an ERC function with events."""

from collections import defaultdict
from typing import Any

from slither.tools.erc_conformance.erc.ercs import generic_erc_checks
from slither.utils.erc import ERC20, ERC20_EVENTS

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
