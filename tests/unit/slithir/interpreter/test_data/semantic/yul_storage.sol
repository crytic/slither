// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format: raw storage in inline assembly. A state
// variable denotes its slot (`x.slot`, `x.offset`), `sstore(x.slot, v)` writes the whole slot
// word (the variables packed with x included), and a storage pointer moves to another slot
contract C {
    uint128 a;
    uint64 b;
    uint256 c;
    uint256[] arr;
    mapping(uint256 => uint256) m;

    function packed() public returns (uint128, uint64, uint256, uint256) {
        a = 1;
        b = 2;
        uint256 slot;
        uint256 offset;
        assembly {
            slot := b.slot
            offset := b.offset
            sstore(b.slot, or(shl(128, 7), 9))
        }
        return (a, b, slot, offset);
    }

    function raw() public returns (uint256 r) {
        c = 5;
        assembly {
            sstore(add(c.slot, 1), 3)
            r := add(sload(c.slot), sload(arr.slot))
        }
    }

    function pointer() public returns (uint256 length, uint256 first) {
        arr.push(11);
        uint256[] storage p = arr;
        assembly {
            p.slot := 0
        }
        length = p.length;
        assembly {
            p.slot := arr.slot
        }
        first = p[0];
    }

    function mappingSlot(uint256 k, uint256 v) public returns (uint256) {
        assembly {
            mstore(0, k)
            mstore(32, m.slot)
            sstore(keccak256(0, 64), v)
        }
        return m[k];
    }
}
// ----
// packed() -> 9, 7, 0, 16
// raw() -> 8
// pointer() -> 2381976568446569244243622252022377480201, 0
// mappingSlot(uint256,uint256): 3, 4 -> 4
