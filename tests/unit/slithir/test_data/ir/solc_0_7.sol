// solc 0.7.6
// test_variable_arguments_keep_their_type
contract VariableArgumentsKeepTheirType {
    struct S { int16 v; }
    function g(int16 a) internal pure returns (int16) { return a; }
    function f(uint8 x) external pure returns (int16) { return g(x); }
    function h(uint8 y) external pure returns (int16) { S memory s = S(y); return s.v; }
    function k() external pure returns (int16) { return g(1) + S(2).v; }
}

// test_slices_are_index_range_operations: calldata slices are IndexRange
contract Slices {
    function f(bytes calldata data, uint256 end, uint256[] calldata values)
        external pure returns (bytes memory, bytes memory, uint256[] memory)
    {
        bytes calldata head = data[:end];
        bytes memory whole = msg.data[4:];
        uint256[] memory items = values[1:end];
        return (head, whole, items);
    }
}
