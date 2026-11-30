contract C {
    // shl(n, 1) shifts 1 left by n: the operand order is correct.
    function mask(uint8 v) external pure returns (uint256 m) {
        assembly {
            m := shl(and(0xff, v), 1)
        }
    }

    // A lookup table indexed by a shift: the operand order is correct.
    function lookup(uint256 x) external pure returns (uint256 r) {
        assembly {
            r := and(0x1f, shr(x, 0x8421084210842108cc6318c6db6d54be))
        }
    }

    // A mask shifted into place: the operand order is correct.
    function maskHigh(uint256 n) external pure returns (uint256 r) {
        assembly {
            r := shl(n, 0xff)
        }
    }

    // Shifts the bit count 8 by a: reported.
    function badShift(uint256 a) external pure returns (uint256 r) {
        assembly {
            r := shr(a, 8)
        }
    }

    // Shifts the bit count 224 by s: reported.
    function badSelector(uint256 s) external pure returns (uint256 r) {
        assembly {
            r := shl(s, 224)
        }
    }
}
