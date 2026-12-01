// test_enum_member_named_like_builtin_member: Enum values named length/balance used to crash the type propagation
contract EnumMemberNamedLikeBuiltinMember {
    enum E { length, balance }
    function g() public returns (E) { E a = E.length; return E.balance; }
}

// test_bytes_push_element_is_bytes1: The element pushed into bytes is a bytes1 (as for pop), not bytes
contract BytesPushElementIsBytes1 {
    bytes b;
    function g() public { b.push(0x01); b.push(); b.pop(); }
}

// test_tuple_swap_reads_components_before_assigning: `(a, m[k]) = (m[k], a)` must not read `a` after it was overwritten.
contract TupleSwapReadsComponentsBeforeAssigning {
    mapping(uint256 => uint256) m;
    function f(uint256 a, uint256 k) external returns (uint256) {
        (a, m[k]) = (m[k], a);
        return a;
    }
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

// test_slice_of_a_call_result_is_typed: the base of `_payload(data)[4:]` is typed only by type propagation, after lowering
contract SliceOfACallResult {
    function _payload(bytes calldata data) internal pure returns (bytes calldata) {
        return data[1:];
    }
    function g(bytes calldata data) external pure returns (bytes memory) {
        return _payload(data)[4:];
    }
}
