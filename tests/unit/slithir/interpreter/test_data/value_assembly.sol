// Inline assembly the value-analysis oracle (test_value_oracle.py) found the analysis wrong on:
// assembly works on 256-bit words, which SlithIR assignments do not convert.
contract Assembly {
    bytes2 public packedA;
    bytes2 public packedB;

    // `y := a` copies the word of a negative int256 into a uint256
    function copyWord(int256 a) external pure returns (uint256 y) {
        assembly {
            y := a
        }
        return y ^ 1;
    }

    // Lowered to `packedB := 256`: packedB is what the slot holds at its offset
    function storeSlot(uint256 w) external returns (uint256 r) {
        assembly {
            sstore(packedB.slot, 256)
            r := sload(packedB.slot)
        }
        r += uint16(packedB) + w % 7;
    }
}
