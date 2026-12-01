"""The ecrecover detector's helpers and finding kinds."""

from slither.detectors.statements.ecrecover import _restricts_caller

RESTRICTED = """
pragma solidity 0.8.30;
contract R {
    address entryPoint;
    modifier onlyEntryPoint() { require(msg.sender == entryPoint); _; }
    function guarded() internal view onlyEntryPoint {}
    function open() internal view {}
}
"""


def test_restricts_caller_sees_modifiers_once(slither_from_solidity_source) -> None:
    """A msg.sender check in a modifier restricts the caller; all_nodes, which the check walks,
    reaches the modifier's nodes once (they used to be walked a second time)"""
    with slither_from_solidity_source(RESTRICTED, "0.8.30") as slither:
        contract = slither.get_contract_from_name("R")[0]
        guarded = contract.get_function_from_signature("guarded()")
        assert guarded is not None
        nodes = guarded.all_nodes()
        modifier_nodes = guarded.modifiers[0].nodes
        assert all(nodes.count(node) == 1 for node in modifier_nodes)
        assert _restricts_caller(guarded)
        assert not _restricts_caller(contract.get_function_from_signature("open()"))
