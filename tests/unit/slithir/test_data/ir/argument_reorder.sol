// solc 0.8.15
// test_internal_call_reorder.sol
contract InternalCallReorderTest {
    function internal_func(uint256 a, bool b, uint256 c) internal {
    }

    function caller() external {
        internal_func({a: 3, c: 5, b: true});
    }
}

// test_overridden_function.sol
contract A {
 function a(uint256 e, uint256 q, uint256 w) internal virtual {}
 function b() public { a({e: 23, w: 34, q: 36}); }
}

contract B is A {
 function a(uint256 q, uint256 ww, uint256 e) internal override {}
}

// test_struct_constructor.sol
contract StructConstructorTest {
    struct S {
        int x;
        int y;
    }

    function test() external {
        S memory p = S({x: 2, y: 3});
        S memory q = S({y: 4, x: 5});
    }
}

