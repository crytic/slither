// crytic/slither#2089: `using Lib for uint[3]` binds on uint[NUM_PHASES] and uint[0x3], whose
// lengths are the same int
library Lib {
    function proj0(uint256[3] memory a) internal pure returns (uint256) {
        return a[0];
    }
}

contract ArrayLength {
    uint256 constant NUM_PHASES = 3;

    using Lib for uint256[3];

    function constantLength(uint256[NUM_PHASES] memory z) external pure returns (uint256) {
        return z.proj0();
    }

    function hexLength(uint256[0x3] memory z) external pure returns (uint256) {
        return z.proj0();
    }
}
