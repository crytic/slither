// SAILFISH TOD amount: anyone can change the amount paid
// @benchmark-solc 0.5.17
// @benchmark-class tod
// @benchmark-expect transaction-order-dependence Splitter.claim allowance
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
