pragma solidity 0.7.6;

// crytic/slither#981: constructors of base contracts are analyzed too
abstract contract Ownable {
    address public owner1;
    address public owner2;

    constructor(address __owner1, address __owner2) {
        require(__owner1 != address(0), "Zero");
        owner1 = __owner1;
        // reported: never checked
        owner2 = __owner2;
    }
}

contract ABC is Ownable {
    address public owner3;

    // not reported: the base constructor checks _owner1 before this body runs
    constructor(address _owner1, address _owner2) Ownable(_owner1, _owner2) {
        owner3 = _owner1;
    }
}

contract DEF is Ownable {
    constructor(address a) Ownable(a, a) {}
}
