pragma solidity 0.8.0;

interface IThing {
    function thing() external;
}

contract Base {
    function base() public {}
}

// The first base is an interface, left out of the graph by default
contract Derived is IThing, Base {
    function thing() external override {}
}
