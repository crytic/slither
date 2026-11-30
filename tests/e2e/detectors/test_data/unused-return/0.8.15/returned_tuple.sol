pragma solidity 0.8.15;

// crytic/slither#2138: a tuple returned as it is by the caller is used
contract Source {
    function pair() public pure returns (uint256, uint256) {
        return (1, 2);
    }
}

contract PassThrough {
    Source public constant SOURCE = Source(address(1));

    function pass() public view returns (uint256, uint256) {
        return SOURCE.pair();
    }

    function drop() public view {
        SOURCE.pair();
    }
}
