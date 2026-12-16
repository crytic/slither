pragma solidity 0.8.24;

library Lib {
    function first(uint256[3] memory a) internal pure returns (uint256) {
        return a[0];
    }
}

contract C {
    using Lib for uint256[3];

    function variable_receiver(uint256 x) public pure returns (uint256) {
        uint256[3] memory arr = [x, x, x];
        return arr.first();
    }

    function literal_receiver(uint256 x) public pure returns (uint256) {
        return [x, x, x].first();
    }
}
