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

// Same library, a different function attached in each base.
library LibD {
    function d1(bytes32 x) internal pure returns (uint256) {
        return uint256(x);
    }

    function d2(bytes32 x) internal pure returns (uint256) {
        return uint256(x) + 2;
    }
}

contract D1 {
    using {LibD.d1} for bytes32;

    function callD1(bytes32 x) external pure returns (uint256) {
        return x.d1();
    }
}

contract D2 {
    using {LibD.d2} for bytes32;

    function callD2(bytes32 x) external pure returns (uint256) {
        return x.d2();
    }
}

contract E is D1, D2 {}
