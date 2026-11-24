// Contract creation whose constructor makes no external call cannot reenter
// @benchmark-solc 0.8.28
// @benchmark-class create-based
// @benchmark-expect none
pragma solidity 0.8.28;

contract Child {
    address public owner;

    constructor(address initialOwner) {
        owner = initialOwner;
    }
}

contract Factory {
    uint256 public deployed;
    mapping(uint256 => address) public children;

    function deploy() external {
        uint256 index = deployed;
        Child child = new Child(msg.sender);
        children[index] = address(child);
        deployed = index + 1;
    }
}
