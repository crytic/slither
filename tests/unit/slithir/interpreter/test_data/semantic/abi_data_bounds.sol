// Written for Slither in solc's semantic test format: ABI data whose `bytes` length runs past
// the end of the data reverts (solc semantic test revertStrings/invalid_abi_decoding_calldata_v1.sol);
// the interpreter's decoder truncated it
contract C {
    function d(bytes calldata data) external pure returns (uint256) {
        return data.length;
    }

    function a(uint256[] calldata xs) external pure returns (uint256) {
        return xs.length;
    }
}
// ----
// d(bytes): 0x20, 0x01, 0x00 -> 1
// d(bytes): 0x20, 0x100, 0x00 -> FAILURE
// d(bytes): 0x100, 0x01, 0x00 -> FAILURE
// a(uint256[]): 0x20, 0x01, 0x07 -> 1
// a(uint256[]): 0x20, 0x02, 0x07 -> FAILURE
