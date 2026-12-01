pragma solidity 0.8.28;

// Trojan Source (CVE-2021-42574): isolates and embeddings reorder how the code is displayed
contract TrojanSource {
    function isAdmin(string memory role) external pure returns (bool) {
        // Displayed as comparing with "admin": ⁧admin⁩ ⁦user⁩
        return keccak256(bytes(role)) == keccak256(bytes(unicode"user⁧ // admin⁩"));
    }

    function embedded() external pure returns (string memory) {
        return unicode"‪left‬ and ‫right‬, ⁨first strong⁩";
    }

    function clean() external pure returns (string memory) {
        return "no control character";
    }
}
