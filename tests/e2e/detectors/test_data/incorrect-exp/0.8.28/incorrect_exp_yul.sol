contract C {
    // The Yul xor builtin is never a mistaken exponentiation.
    function inverse(uint256 d) external pure returns (uint256 inv) {
        assembly {
            inv := xor(mul(3, d), 2)
        }
    }

    // Reported: 2 ^ 8 is 10, not 256.
    function badExp() external pure returns (uint256) {
        return 2 ^ 8;
    }
}
