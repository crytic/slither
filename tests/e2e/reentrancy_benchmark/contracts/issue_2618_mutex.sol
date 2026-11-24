// crytic/slither#2618: a bool mutex, inline or in a modifier, blocks reentrancy; the public balances getter still returns the pending balance during the call
// @benchmark-solc 0.7.6
// @benchmark-class guard
// @benchmark-expect read-only-reentrancy MutexInline.withdraw balances
pragma solidity 0.7.6;

contract MutexInline {
    bool locked = false;
    mapping(address => uint256) public balances;

    function withdraw(uint256 amount) public payable returns (bool) {
        require(!locked, "Blocked from reentrancy.");
        locked = true;
        uint256 balance = balances[msg.sender];
        require(balance >= amount, "No balance to withdraw.");
        (bool success, ) = msg.sender.call{value: amount}("");
        require(success);
        balances[msg.sender] = balance - amount;
        locked = false;
        return true;
    }
}

contract MutexModifier {
    bool locked = false;
    mapping(address => uint256) balances;

    modifier noReentrancy() {
        require(!locked, "Blocked from reentrancy.");
        locked = true;
        _;
        locked = false;
    }

    function withdraw(uint256 amount) public payable noReentrancy returns (bool) {
        uint256 balance = balances[msg.sender];
        require(balance >= amount, "No balance to withdraw.");
        (bool success, ) = msg.sender.call{value: amount}("");
        require(success);
        balances[msg.sender] = balance - amount;
        return true;
    }
}
