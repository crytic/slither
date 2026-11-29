// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format: the arithmetic of inline assembly, on
// unchecked words (division by zero is zero), with the signed operations, and the words of
// Solidity values (signed integers sign extended, bytesN left aligned, bool 0 or 1)
contract C {
    function arithmetic(uint256 a, uint256 b) public pure returns (uint256 q, uint256 r, uint256 e, uint256 s) {
        assembly {
            q := div(a, b)
            r := mod(a, b)
            e := exp(a, b)
            s := sub(a, b)
        }
    }

    function signed(int256 a, int256 b) public pure returns (int256 q, int256 r, bool less, int256 shifted) {
        assembly {
            q := sdiv(a, b)
            r := smod(a, b)
            less := slt(a, b)
            shifted := sar(4, a)
        }
    }

    function bits(uint256 x) public pure returns (uint256 b, uint256 e, uint256 m, uint256 l) {
        assembly {
            b := byte(31, x)
            e := signextend(0, x)
            m := mulmod(x, x, 0)
            l := shl(256, x)
        }
    }

    function words(int8 a, bytes2 b, bool c) public pure returns (uint256 x, uint256 y, uint256 z, int8 back) {
        assembly {
            x := a
            y := b
            z := c
            back := x
        }
    }

    function narrow() public pure returns (uint8 n, bytes1 f, address a) {
        assembly {
            n := 0x1234
            f := 0x1234
            a := not(0)
        }
    }
}
// ----
// arithmetic(uint256,uint256): 7, 0 -> 0, 0, 1, 7
// arithmetic(uint256,uint256): 7, 2 -> 3, 1, 49, 5
// signed(int256,int256): -7, 2 -> -3, -1, true, -1
// bits(uint256): 0x1ff -> 0xff, -1, 0, 0
// words(int8,bytes2,bool): -1, "ab", true -> -1, 0x6162000000000000000000000000000000000000000000000000000000000000, 1, -1
// narrow() -> 0x34, 0x00, 0xffffffffffffffffffffffffffffffffffffffff
