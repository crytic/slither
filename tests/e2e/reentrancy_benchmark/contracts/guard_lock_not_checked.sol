// The lock is set but never checked
// @benchmark-solc 0.8.28
// @benchmark-class guard
// @benchmark-expect reentrancy-eth Vault.withdraw balances
// @benchmark-expect reentrancy-eth Vault.withdrawAll balances
pragma solidity 0.8.28;

contract Vault {
    bool locked;

    modifier lock() {
        locked = true;
        _;
        locked = false;
    }

    mapping(address => uint256) balances;

    function deposit() external payable lock {
        balances[msg.sender] += msg.value;
    }

    function withdraw(uint256 amount) external lock {
        uint256 balance = balances[msg.sender];
        require(balance >= amount);
        (bool ok, ) = msg.sender.call{value: amount}("");
        require(ok);
        balances[msg.sender] = balance - amount;
    }

    function withdrawAll() external lock {
        uint256 balance = balances[msg.sender];
        (bool ok, ) = msg.sender.call{value: balance}("");
        require(ok);
        balances[msg.sender] = 0;
    }
}
