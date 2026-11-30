// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format: inline assembly on memory values. A memory
// variable is the address of its value (a length word, then one word per item), assembly writes
// are seen by Solidity code and the other way round, and a pointer assigned to a memory variable
// makes it the value at that address
contract C {
    struct S {
        uint256 x;
        bytes b;
    }

    function lengths(uint256[] memory xs, bytes memory b) public pure returns (uint256, uint256, uint256) {
        uint256 l;
        uint256 first;
        uint256 bl;
        assembly {
            l := mload(xs)
            first := mload(add(xs, 32))
            bl := mload(b)
        }
        return (l, first, bl);
    }

    function writes() public pure returns (uint256[] memory xs) {
        xs = new uint256[](3);
        xs[0] = 1;
        assembly {
            mstore(add(xs, 64), 5)
            mstore(xs, 2)
        }
        xs[1] += 1;
    }

    function allocate(uint256 n) public pure returns (bytes memory b) {
        assembly {
            b := mload(0x40)
            mstore(b, n)
            for { let i := 0 } lt(i, n) { i := add(i, 1) } {
                mstore8(add(add(b, 32), i), add(0x61, i))
            }
            mstore(0x40, add(add(b, 32), and(add(n, 31), not(31))))
        }
        b[0] = "z";
    }

    function hash(uint256 a, uint256 b) public pure returns (bool) {
        bytes memory data = abi.encode(a, b);
        bytes32 h;
        assembly {
            h := keccak256(add(data, 32), mload(data))
        }
        return h == keccak256(abi.encode(a, b));
    }

    function nested() public pure returns (uint256, bytes memory) {
        S memory s = S(4, "abc");
        uint256 x;
        assembly {
            x := mload(s)
            let b := mload(add(s, 32))
            mstore8(add(b, 32), 0x41)
        }
        return (x, s.b);
    }

    function fixedArray() public pure returns (uint256[2] memory a) {
        a[1] = 3;
        assembly {
            mstore(a, add(mload(add(a, 32)), 1))
        }
    }
}
// ----
// lengths(uint256[],bytes): 0x40, 0xa0, 2, 7, 8, 3, "abc" -> 2, 7, 3
// writes() -> 0x20, 2, 1, 6
// allocate(uint256): 3 -> 0x20, 3, "zbc"
// hash(uint256,uint256): 1, 2 -> true
// nested() -> 4, 0x40, 3, "Abc"
// fixedArray() -> 4, 3
