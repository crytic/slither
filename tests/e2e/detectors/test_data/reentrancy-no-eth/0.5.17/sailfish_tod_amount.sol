// SAILFISH TOD amount: anyone can change the amount paid
pragma solidity ^0.5.0;

contract Splitter {
    mapping(address => uint256) allowance;

    function grant(address user, uint256 amount) public {
        allowance[user] = amount;
    }

    function claim() public {
        msg.sender.transfer(allowance[msg.sender]);
    }
}
