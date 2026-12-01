pragma solidity 0.8.0;

contract UnitA {
    uint256 public valueA;

    modifier onlyPositive(uint256 x) {
        require(x > 0);
        _;
    }

    function functionOfA(uint256 x) external onlyPositive(x) {
        valueA = x;
    }
}
