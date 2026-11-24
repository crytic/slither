// crytic/slither#1062: a call to a library view function cannot reenter
// @benchmark-solc 0.6.12
// @benchmark-class internal-call
// @benchmark-expect none
pragma solidity 0.6.12;

library Math {
    function max(uint256 a, uint256 b) public pure returns (uint256) {
        return a > b ? a : b;
    }
}

contract UsesLibrary {
    uint256 high;

    function update(uint256 value) external {
        uint256 current = high;
        high = Math.max(current, value);
    }
}
