// test_overloaded_call_with_inline_array_argument: An inline array argument used to crash the overload resolution ('list' has no 'type')
contract OverloadedCallWithInlineArrayArgument {
    function f(uint8[2] memory a) public {}
    function f(uint8[3] memory a) public {}
    function g() public { this.f([1, 2]); }
}

// test_abi_decode_tuple_types_are_types: abi.decode into a tuple with a library struct used to put a ReferenceVariable in the tuple type
library AbiDecodeTupleTypesAreTypesL { struct S { uint a; } }
contract AbiDecodeTupleTypesAreTypesC {
    function g(bytes memory d) public returns (uint) {
        (AbiDecodeTupleTypesAreTypesL.S memory s, uint x) = abi.decode(d, (AbiDecodeTupleTypesAreTypesL.S, uint));
        (uint y, bool b) = abi.decode(d, (uint, bool));
        return s.a + x + y;
    }
}

// test_return_of_a_call_returning_nothing
type Int is int;
library ReturnOfACallReturningNothingLib { function f(Int r) internal {} }
contract ReturnOfACallReturningNothingT {
    using ReturnOfACallReturningNothingLib for Int;
    function g() internal {}
    function using_for_call(Int b) public { return b.f(); }
    function library_call(Int b) public { return ReturnOfACallReturningNothingLib.f(b); }
    function internal_call() public { return g(); }
}

// test_assignment_evaluates_right_hand_side_first: solc (legacy and via-IR) evaluates the right-hand side of an assignment first.
contract AssignmentEvaluatesRightHandSideFirst {
    mapping(uint256 => uint256) m;
    uint256[4] arr;
    uint256 t;
    function l() internal returns (uint256) { t = t * 10 + 1; return 1; }
    function r() internal returns (uint256) { t = t * 10 + 2; return 2; }
    function k() internal returns (uint256) { t = t * 10 + 3; return 3; }
    function assign() external { m[l()] = r(); }
    function compound() external { m[l()] += r(); }
    function tuple() external { (arr[l()], arr[k()]) = (r(), 4); }
    function nested() external { arr[l()] = arr[k()] = r(); }
}
