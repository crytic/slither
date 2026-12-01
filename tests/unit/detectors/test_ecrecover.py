"""The ecrecover detector's helpers and finding kinds."""

import shutil
from pathlib import Path

from slither import Slither
from slither.detectors.statements.ecrecover import EcrecoverMalleable, _restricts_caller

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


OZ = (
    Path(__file__).resolve().parents[2]
    / "e2e/compilation/test_data/test_node_modules/node_modules/@openzeppelin/contracts/utils"
)

USES_OZ = """
pragma solidity 0.8.20;
import {ECDSA} from "./utils/cryptography/ECDSA.sol";
contract UsesOZ {
    function recover(bytes32 h, bytes memory sig) external pure returns (address) {
        return ECDSA.recover(h, sig);
    }
    function recoverVs(bytes32 h, bytes32 r, bytes32 vs) external pure returns (address) {
        return ECDSA.recover(h, r, vs);
    }
    function raw(bytes32 h, uint8 v, bytes32 r, bytes32 s) external pure returns (address) {
        return ecrecover(h, v, r, s);
    }
}
"""


def test_openzeppelin_ecdsa_is_not_malleable(tmp_path, solc_binary_path) -> None:
    """OpenZeppelin's ECDSA (v4.4) rejects a high s; only the raw ecrecover is reported"""
    shutil.copytree(OZ, tmp_path / "utils")
    source = tmp_path / "UsesOZ.sol"
    source.write_text(USES_OZ)
    slither = Slither(source.as_posix(), solc=solc_binary_path("0.8.20"))
    slither.register_detector(EcrecoverMalleable)
    reported = [r["description"].split(" (")[0] for r in slither.run_detectors()[0]]
    assert reported == ["UsesOZ.raw(bytes32,uint8,bytes32,bytes32)"]
