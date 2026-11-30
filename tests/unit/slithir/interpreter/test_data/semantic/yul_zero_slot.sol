// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format, after solc's semantic test
// inlineAssembly/mcopy.sol: a zero `bytes` or dynamic array in memory is not allocated, it points
// to the zero slot (0x60), so assembly writing through it writes the memory that follows
contract C {
    function f(bytes memory src) public pure returns (bytes memory dst) {
        assembly {
            mcopy(add(dst, 0x1f), add(src, 0x1f), 0x01)
            mcopy(add(dst, 0x20), add(src, 0x00), 0x08)
        }
    }
}
// ----
// f(bytes): 0x20, 0x20, 0xffeeddccbbaa9988776655443322110000112233445566778899aabbccddeeff -> 0x20, 0x20, 0x20
