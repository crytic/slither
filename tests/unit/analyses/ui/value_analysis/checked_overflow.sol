//@ known-bug: value_analysis: a checked operation that always overflows does not end the path
// 255 + 1 does not fit in uint8, so the checked addition reverts (value_transfer._fit).

contract CheckedOverflow {
    function checkedOverflow() external pure returns (uint8 z) {
        uint8 x = 255;
        z = x + 1;
        return z; //~ unreachable
    }
}
