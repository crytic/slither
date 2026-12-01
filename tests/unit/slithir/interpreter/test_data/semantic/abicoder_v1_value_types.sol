// Written for Slither in solc's semantic test format: ABI coder v1 truncates an argument of a
// user defined value type (solc semantic test userDefinedValueType/conversion_abicoderv1.sol)
pragma abicoder v1;
type U8 is uint8;
contract C {
    function j(U8 a) external pure returns (uint256) {
        return U8.unwrap(a);
    }
}
// ====
// ABIEncoderV1Only: true
// compileViaYul: false
// ----
// j(uint8): 257 -> 1
