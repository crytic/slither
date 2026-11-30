pragma solidity 0.8.0;

// crytic/slither#1875: library functions used only through function pointers are not dead
library Ops {
    function add(uint256 a, uint256 b) internal pure returns (uint256) {
        return a + b;
    }

    function mul(uint256 a, uint256 b) internal pure returns (uint256) {
        return a * b;
    }

    function table() internal pure returns (function(uint256, uint256) internal pure returns (uint256)[2] memory fs) {
        fs[0] = add;
        fs[1] = mul;
    }
}

contract Interpreter {
    function eval(uint256 op, uint256 a, uint256 b) external pure returns (uint256) {
        return Ops.table()[op](a, b);
    }

    function unused() internal pure returns (uint256) {
        return 1;
    }
}
