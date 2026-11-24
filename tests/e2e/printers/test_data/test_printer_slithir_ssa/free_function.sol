pragma solidity ^0.8.0;

function square(uint256 val) pure returns (uint256) {
    return val * val;
}

contract A {
    function f(uint256 x) external pure returns (uint256) {
        return square(x);
    }
}
