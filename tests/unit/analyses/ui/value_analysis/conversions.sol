//@ solc: 0.6.12
// Constant conversions wrap to the target type.

contract K {
    function maxUint() public pure returns (uint) {
        uint m = uint256(-1);
        return m; //~ value: m == 0xffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff
    }

    function maxUint8() public pure returns (uint) {
        uint m = uint8(-1);
        return m; //~ value: m == 255
    }
}
