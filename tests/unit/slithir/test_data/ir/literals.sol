// test_negative_literals_are_constants: `-5` is a rational constant, not `0 - 5` computed (and underflowing) in uint256.
contract NegativeLiteralsAreConstants {
    function f(int16 y) external pure returns (int8, int16, int256, int128) {
        int8 x = -5;
        int16 z = -5 * y;
        int256 w = -(2**255);
        int128 big = int128(-15020747223577971847873055805199241511);
        return (x, z, w, big);
    }
}

// test_literal_arithmetic_is_folded: `2**256 - 1` is a rational constant: computing `2**256` in uint256 would overflow.
contract LiteralArithmeticIsFolded {
    function f() external pure returns (uint256, int256) {
        return (2**256 - 1, (1 - 2) * 3);
    }
}

// test_negation_of_reference_is_typed_by_the_reference
contract NegationOfReferenceIsTypedByTheReference {
    function f(int256[] memory data) external pure returns (int256) { return -data[0]; }
}

// test_shift_amount_literal_keeps_an_unsigned_type: In `x >> 200` with an int8 `x`, 200 is not an int8.
contract ShiftAmountLiteralKeepsAnUnsignedType {
    function f(int8 x) external pure returns (int8) { return x >> 200; }
}

// test_value_members_are_temporaries
interface ValueMembersAreTemporariesI { function f() external; }
contract ValueMembersAreTemporariesK {
    event E(uint256);
    function selectors() external pure returns (bytes4, bytes32, bytes4) {
        return (ValueMembersAreTemporariesI.f.selector, E.selector, type(ValueMembersAreTemporariesI).interfaceId);
    }
    function balances() external view returns (uint256) {
        return msg.sender.balance;
    }
    function code() external pure returns (bytes memory) {
        return type(ValueMembersAreTemporariesChild).creationCode;
    }
    function literals() external pure returns (bytes memory, bytes memory) {
        return (hex"ff00", "0x12");
    }
}
contract ValueMembersAreTemporariesChild {}
