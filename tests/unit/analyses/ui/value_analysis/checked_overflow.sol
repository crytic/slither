// 255 + 1 does not fit in uint8, so the checked addition reverts (value_transfer._fit).

contract CheckedOverflow {
    function checkedOverflow() external pure returns (uint8 z) {
        uint8 x = 255;
        z = x + 1;
        return z; //~ unreachable
    }

    function sometimes(uint8 x) external pure returns (uint8 z) {
        require(x >= 250);
        z = x + 1;
        return z; //~ !unreachable
        //~| value: z in [251, 255]
    }

    function wraps() external pure returns (uint8 z) {
        uint8 x = 255;
        unchecked {
            z = x + 1;
        }
        return z; //~ !unreachable
    }
}
