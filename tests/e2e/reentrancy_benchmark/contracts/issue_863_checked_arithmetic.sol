// crytic/slither#863 with checked arithmetic: if withdrawAll() is reentered, the outer balances -= amount reverts the whole transaction
// @benchmark-solc 0.8.28
// @benchmark-class cross-function
// @benchmark-expect none
pragma solidity 0.8.28;

interface Receiver {
    function receiveFunds() external payable;
}

contract Bank {
    mapping(address => uint256) balances;

    function withdraw(uint256 amount) public {
        require(amount <= balances[msg.sender]);
        Receiver(msg.sender).receiveFunds{value: amount}();
        balances[msg.sender] -= amount;
    }

    function withdrawAll() public {
        uint256 amount = balances[msg.sender];
        balances[msg.sender] = 0;
        Receiver(msg.sender).receiveFunds{value: amount}();
    }
}
