// Written for Slither in solc's semantic test format: ABI coder v1 panics (0x21) on an enum
// argument out of range, where v2 reverts without data, and the getter of a mapping takes an
// enum key as it is (solc semantic tests types/mapping_enum_key_v1.sol and
// types/mapping_enum_key_getter_v1.sol)
pragma abicoder v1;
contract C {
    enum E { A, B, C }
    mapping(E => uint8) public table;

    function get(E k) public view returns (uint8) {
        return table[k];
    }
}
// ====
// ABIEncoderV1Only: true
// compileViaYul: false
// ----
// get(uint8): 2 -> 0
// get(uint8): 3 -> FAILURE, hex"4e487b71", 0x21
// table(uint8): 0xa7 -> 0
