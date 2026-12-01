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
    mapping(bytes32 => bool) used;
    address signer;
    function viaOZ(bytes32 h, bytes memory sig) external {
        require(!used[keccak256(sig)]);
        used[keccak256(sig)] = true;
        require(ECDSA.recover(h, sig) == signer);
    }
    function viaOZVs(bytes32 h, bytes32 r, bytes32 vs) external {
        used[keccak256(abi.encodePacked(r, vs))] = true;
        require(ECDSA.recover(h, r, vs) == signer);
    }
    function raw(bytes32 h, uint8 v, bytes32 r, bytes32 s) external {
        used[keccak256(abi.encodePacked(r, s, v))] = true;
        require(ecrecover(h, v, r, s) == signer);
    }
}
"""


def _malleable(tmp_path, solc: str, source: str, ozlib: bool = False) -> list[str]:
    if ozlib:
        shutil.copytree(OZ, tmp_path / "utils")
    path = tmp_path / "Source.sol"
    path.write_text(source)
    slither = Slither(path.as_posix(), solc=solc)
    slither.register_detector(EcrecoverMalleable)
    return [r["description"].split(" (")[0] for r in slither.run_detectors()[0]]


def test_openzeppelin_ecdsa_is_not_malleable(tmp_path, solc_binary_path) -> None:
    """OpenZeppelin's ECDSA (v4.4) rejects a high s; only the raw ecrecover is reported"""
    reported = _malleable(tmp_path, solc_binary_path("0.8.20"), USES_OZ, ozlib=True)
    assert reported == ["UsesOZ.raw(bytes32,uint8,bytes32,bytes32)"]


KEYED_AND_PERMIT = """
pragma solidity 0.8.20;
contract C {
    mapping(bytes32 => bool) usedSignatures;
    mapping(address => uint256) nonces;
    address signer;
    function claim(uint256 amount, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 id = keccak256(abi.encodePacked(r, s, v));
        require(!usedSignatures[id]);
        usedSignatures[id] = true;
        require(ecrecover(keccak256(abi.encode(amount)), v, r, s) == signer);
    }
    function permit(address owner, uint256 value, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 digest = keccak256(abi.encode(owner, value, nonces[owner]++));
        require(ecrecover(digest, v, r, s) == owner);
    }
}
"""


def test_only_signature_keyed_replay_protection_is_reported(tmp_path, solc_binary_path) -> None:
    """A used-set keyed by the signature takes (r, n - s, v ^ 1) as new; a permit whose digest
    holds a nonce does not care which of the two signatures it gets"""
    reported = _malleable(tmp_path, solc_binary_path("0.8.20"), KEYED_AND_PERMIT)
    assert reported == ["C.claim(uint256,uint8,bytes32,bytes32)"]
