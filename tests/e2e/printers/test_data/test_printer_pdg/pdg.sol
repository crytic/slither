pragma solidity 0.8.0;
contract C {
    uint256 total;
    function f(uint256 x, bool up) external returns (uint256) {
        uint256 y = x;
        if (up) {
            y = x + 1;
        }
        total = y;
        return y;
    }
}
