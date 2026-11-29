// A's body is parsed before B's header is analyzed: splitting the ternary in an argument of an
// attached B function needed B.g's visibility (Aave crashed on it)
library A {
    using B for uint256;

    function f(uint256 x, bool c) internal returns (uint256) {
        return x.g(c ? 1 : 2);
    }
}

library B {
    function g(uint256 x, uint256 y) internal returns (uint256) {
        return x + y;
    }

    function h(uint256 x) external view returns (uint256) {
        return x;
    }
}

contract C {
    function run(uint256 x, bool c) external returns (uint256) {
        return A.f(x, c);
    }
}
