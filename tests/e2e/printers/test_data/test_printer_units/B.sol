pragma solidity 0.8.0;

contract UnitB {
    uint256 public valueB;

    constructor() {
        valueB = 1;
    }

    function functionOfB(uint256 x) external {
        require(x > 0);
        valueB = x;
    }
}
