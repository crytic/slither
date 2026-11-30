// The types of builtin results
contract BuiltinTypes {
    // crytic/slither#1910: blockhash returns a bytes32 in Solidity and a word in Yul
    function blockHashes() external view returns (bytes32 a, uint256 w) {
        a = blockhash(block.number - 1);
        assembly {
            w := blockhash(sub(number(), 1))
        }
    }
}
