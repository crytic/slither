pragma solidity 0.7.6;

// crytic/slither#981: a parameter checked by the base constructor before the derived body runs
abstract contract Owned {
    address public owner1;

    constructor(address first) {
        require(first != address(0), "zero");
        owner1 = first;
    }
}

contract Derived is Owned {
    address public owner2;
    address public owner3;

    constructor(address first, address second) Owned(first) {
        owner2 = second;
        owner3 = first;
    }
}
