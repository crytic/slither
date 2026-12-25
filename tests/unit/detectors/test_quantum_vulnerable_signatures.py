from slither.detectors.statements.quantum_vulnerable_signatures import (
    QuantumVulnerableSignatures,
)


def test_quantum_vulnerable_signatures_try_recover_callers(
    slither_from_solidity_source,
) -> None:
    # `ECDSA.tryRecover` is the non-reverting variant most current
    # OpenZeppelin integrations call. Its call sites must be flagged
    # directly, not only through the `recover` call inside the library.
    # A same-named function in a differently named library must not match.
    source = """
        library ECDSA {
            function recover(bytes32 hash, bytes memory signature)
                internal
                pure
                returns (address)
            {
                bytes32 r;
                bytes32 s;
                uint8 v;
                assembly {
                    r := mload(add(signature, 0x20))
                    s := mload(add(signature, 0x40))
                    v := byte(0, mload(add(signature, 0x60)))
                }
                return ecrecover(hash, v, r, s);
            }

            function tryRecover(bytes32 hash, bytes memory signature)
                internal
                pure
                returns (address recoveredAddress, bool success)
            {
                recoveredAddress = recover(hash, signature);
                success = recoveredAddress != address(0);
            }
        }

        library SigUtils {
            function tryRecover(bytes32 hash, bytes memory signature)
                internal
                pure
                returns (bytes32, bool)
            {
                return (keccak256(abi.encodePacked(hash, signature)), true);
            }
        }

        contract SignatureVerifier {
            using ECDSA for bytes32;

            address public lastSigner;
            bool public lastSuccess;

            function verifyTryLibrary(bytes32 hash, bytes memory sig) external {
                (lastSigner, lastSuccess) = hash.tryRecover(sig);
            }

            function verifyTryQualified(bytes32 hash, bytes memory sig) external {
                (lastSigner, lastSuccess) = ECDSA.tryRecover(hash, sig);
            }
        }

        contract UsesSigUtils {
            using SigUtils for bytes32;

            function combineTry(bytes32 hash, bytes memory sig)
                external
                pure
                returns (bytes32, bool)
            {
                return hash.tryRecover(sig);
            }
        }
    """
    with slither_from_solidity_source(source, solc_version="0.8.29") as slither:
        slither.register_detector(QuantumVulnerableSignatures)
        results = slither.run_detectors()
        descriptions = [
            result["description"] for detector_results in results for result in detector_results
        ]
        assert any("verifyTryLibrary" in description for description in descriptions)
        assert any("verifyTryQualified" in description for description in descriptions)
        assert not any("combineTry" in description for description in descriptions)
