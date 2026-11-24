// SAILFISH TOD transfer: whether the transfer happens depends on state anyone can change
// @benchmark-solc 0.5.17
// @benchmark-class tod
// @benchmark-expect transaction-order-dependence Splitter.claim allowance
pragma solidity ^0.5.0;

contract Splitter {
    mapping(address => uint256) allowance;

    function grant(address user, uint256 amount) public {
        allowance[user] = amount;
    }

    function claim(uint256 amount) public {
        if (allowance[msg.sender] >= amount) {
            allowance[msg.sender] = allowance[msg.sender] - amount;
            msg.sender.transfer(amount);
        }
    }
}
