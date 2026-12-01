pragma solidity 0.8.28;

contract ArithmeticBeforeWidening {
    uint64 rate;
    uint64 duration;
    uint8 shift;

    // The product is computed in uint64, then widened
    function bad0() external view returns (uint256) {
        return rate * duration;
    }

    // An explicit conversion of the result is just as late
    function bad1() external view returns (uint256 total) {
        total = uint256(rate + duration);
    }

    function bad2() external view returns (uint256) {
        uint256 scaled = rate << shift;
        return scaled;
    }

    // An operand is widened first: computed in uint256
    function good0() external view returns (uint256) {
        return uint256(rate) * duration;
    }

    // Computed and kept in uint64
    function good1() external view returns (uint64) {
        return rate * duration;
    }

    // A subtraction never exceeds its operands' type
    function good2() external view returns (uint256) {
        return rate - duration;
    }

    // Constant arithmetic is folded
    function good3() external pure returns (uint256) {
        return uint8(2) * uint8(3);
    }

    // Bounded by the checks: the product fits uint8
    function good4(uint8 a, uint8 b) external pure returns (uint256) {
        require(a < 10 && b < 10);
        return a * b;
    }
}
