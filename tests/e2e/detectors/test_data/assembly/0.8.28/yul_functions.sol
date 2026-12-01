contract C {
    // Reported once: the Yul functions declared in its blocks are part of the finding
    function log(uint256 a, uint256 b) external pure returns (uint256 r) {
        assembly {
            function double(x) -> y {
                y := add(x, x)
            }
            function triple(x) -> y {
                y := add(double(x), x)
            }
            r := add(double(a), triple(b))
        }
    }

    function plain(uint256 a) external pure returns (uint256) {
        return a + 1;
    }
}
