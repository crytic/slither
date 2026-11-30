contract FunctionValues {
    function(uint256) internal pure returns (uint256) stored = triple;
    uint256 initial = seed();

    function inc(uint256 a) internal pure returns (uint256) {
        return a + 1;
    }

    function dec(uint256 a) internal pure returns (uint256) {
        return a - 1;
    }

    function triple(uint256 a) internal pure returns (uint256) {
        return a * 3;
    }

    function half(uint256 a) internal pure returns (uint256) {
        return a / 2;
    }

    // Called only by a function used as a value.
    function twice(uint256 a) internal pure returns (uint256) {
        return a * 2;
    }

    function quadruple(uint256 a) internal pure returns (uint256) {
        return twice(twice(a));
    }

    // Called only by a state variable initializer.
    function seed() internal pure returns (uint256) {
        return 7;
    }

    function pick(bool up) internal pure returns (function(uint256) internal pure returns (uint256)) {
        return up ? inc : dec;
    }

    function call(
        function(uint256) internal pure returns (uint256) f,
        uint256 x
    ) internal pure returns (uint256) {
        return f(x);
    }

    function run(uint256 x, bool up) external view returns (uint256) {
        return pick(up)(x) + call(half, x) + call(quadruple, x) + stored(x) + initial;
    }

    // Reported: never called nor referenced.
    function unused(uint256 a) internal pure returns (uint256) {
        return a * 5;
    }
}
