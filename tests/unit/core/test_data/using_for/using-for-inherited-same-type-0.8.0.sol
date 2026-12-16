library LibA {
    function a(bytes32 x) internal pure returns (uint256) {
        return uint256(x);
    }
}

library LibB {
    function b(bytes32 x) internal pure returns (uint256) {
        return uint256(x) + 1;
    }
}

contract A {
    using LibA for bytes32;

    function callA(bytes32 x) external pure returns (uint256) {
        return x.a();
    }
}

contract B {
    using LibB for bytes32;

    function callB(bytes32 x) external pure returns (uint256) {
        return x.b();
    }
}

contract C is A, B {}
