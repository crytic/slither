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

// test_mixed_width_sum_reaches_its_using_for: crytic/slither#3103, `(a + d)` is a uint256, so `using SafeCastLib for uint256` applies
library SafeCastLib {
    function safeCastTo128(uint256 x) internal pure returns (uint128) { return uint128(x); }
}
contract MixedWidthSum {
    using SafeCastLib for uint256;
    function left(uint128 a, uint256 d) external pure returns (uint128) {
        return (a + d).safeCastTo128();
    }
    function right(uint128 a, uint256 d) external pure returns (uint128) {
        return (d + a).safeCastTo128();
    }
}

// test_yul_function_does_not_shadow_external_target: crytic/slither#2839, the Yul `function f` inside State.f is not a call target of s.f()
contract YulShadowState {
    function f() public returns (uint256) {
        assembly { function f() {} }
        return 0;
    }
}
contract YulShadowCaller {
    uint256 y;
    YulShadowState s;
    function g() public { y = s.f(); }
}

// test_inherited_body_uses_its_declaring_contract: crytic/slither#3082, Derived's own directives must not replace Base's in Base.a
library InheritedBodyLibA { function ping(uint256 v) internal pure returns (uint256) { return v + 1; } }
abstract contract InheritedBodyBase {
    using InheritedBodyLibA for *;
    function a(uint256 v) public pure returns (uint256) { return v.ping(); }
}
library InheritedBodyLibB { function other(bytes32 v) internal pure returns (bytes32) { return v; } }
contract InheritedBodyDerived is InheritedBodyBase {
    using InheritedBodyLibB for *;
}

// test_each_base_keeps_its_directive: using for resolves in the contract declaring the function
library EachBaseLibA { function ping(uint256 v) internal pure returns (uint256) { return v + 1; } }
library EachBaseLibB { function pong(uint256 v) internal pure returns (uint256) { return v + 2; } }
abstract contract EachBaseA {
    using EachBaseLibA for uint256;
    function a(uint256 v) public pure returns (uint256) { return v.ping(); }
}
abstract contract EachBaseB {
    using EachBaseLibB for uint256;
    function b(uint256 v) public pure returns (uint256) { return v.pong(); }
}
contract EachBaseDerived is EachBaseA, EachBaseB {
    function c(uint256 v) public pure returns (uint256) { return 0; }
}
