pragma solidity 0.8.0;

// crytic/slither#1505: locals declared by a tuple assignment in each branch are initialized
contract Branches {
    function pair() public pure returns (int256, string memory) {
        return (0, "hello");
    }

    function pick(bool a) public pure returns (string memory) {
        if (a) {
            (int256 x, string memory z) = pair();
            return z;
        } else {
            (int256 x, string memory z) = pair();
            return z;
        }
    }

    function uninitialized() public pure returns (uint256) {
        uint256 y;
        return y;
    }
}
