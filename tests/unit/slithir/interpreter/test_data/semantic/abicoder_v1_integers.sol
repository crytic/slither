// Written for Slither in solc's semantic test format: ABI coder v1 truncates integer arguments
// and sign extends signed ones instead of reverting on dirty high bits (solc semantic tests
// arithmetics/checked_add_v1.sol and operators/shifts/shift_right_negative_lvalue_signextend_*)
pragma abicoder v1;
contract C {
    function u(uint16 a) public pure returns (uint256) {
        return a;
    }

    function s(int8 a) public pure returns (int256) {
        return a;
    }

    function add(uint16 a, uint16 b) public pure returns (uint16) {
        return a + b;
    }
}
// ====
// ABIEncoderV1Only: true
// compileViaYul: false
// ----
// u(uint16): 0x10102 -> 0x0102
// s(int8): 0x99 -> -103
// s(int8): 0x17f -> 127
// add(uint16,uint16): 65536, 0 -> 0
// add(uint16,uint16): 65535, 1 -> FAILURE, hex"4e487b71", 0x11
