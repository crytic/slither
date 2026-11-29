// Written for Slither in solc's semantic test format: ABI coder v1 reads a bool as its word
// being non zero, and keeps the bytes of an address or a fixed bytes argument (solc semantic
// tests abicoder/cleanup/bool_v1.sol, cleanup/cleanup_address_types_v1.sol and
// cleanup/cleanup_bytes_types_v1.sol)
pragma abicoder v1;
contract C {
    function b(bool x) public pure returns (bool) {
        return x;
    }

    function a(address x) public pure returns (address) {
        return x;
    }

    function f(bytes2 x) public pure returns (bytes2) {
        return x;
    }
}
// ====
// ABIEncoderV1Only: true
// compileViaYul: false
// ----
// b(bool): 2 -> true
// b(bool): 0xff00 -> true
// a(address): 0xffff1234567890123456789012345678901234567890 -> 0x1234567890123456789012345678901234567890
// f(bytes2): "abc" -> "ab"
