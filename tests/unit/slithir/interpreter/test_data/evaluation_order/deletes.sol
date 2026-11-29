// `delete` of an element of `bytes` (solc >= 0.4.24): the legacy code generator before 0.8.37
// clears the 32 bytes starting at the element in memory, via-IR only the element (found by
// divergences/delete_defines_version.sol run with legacy bytecode). Near the end of the data, the
// word reaches into the next memory object (the top bytes of the length of a `bytes` allocated
// next), which the interpreter reports as unsupported.
contract Deletes {
    bytes stored;

    function filled(uint n) internal pure returns (bytes memory d) {
        d = new bytes(n);
        for (uint i = 0; i < n; i++) {
            d[i] = 0x41;
        }
    }

    function memoryElement() public pure returns (bytes memory d) {
        d = filled(40);
        delete d[0];
    }

    function memoryMiddle() public pure returns (bytes memory d) {
        d = filled(40);
        delete d[5];
    }

    function storageElement() public returns (bytes memory) {
        stored = filled(40);
        delete stored[1];
        return stored;
    }
}
