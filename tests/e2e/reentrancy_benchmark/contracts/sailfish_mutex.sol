// SAILFISH mutex: the lock blocks reentering withdraw, and deposit() only adds to the balance; balanceOf() still sees the pending balance (read-only reentrancy)
// @benchmark-solc 0.4.24
// @benchmark-class guard
// @benchmark-expect read-only-reentrancy Vault.withdraw credit
pragma solidity ^0.4.24;

contract Vault {
    mapping(address => uint256) credit;
    bool busy;

    constructor() public {
        busy = false;
    }

    function balanceOf(address who) public view returns (uint256) {
        return credit[who];
    }

    function deposit() public payable {
        credit[msg.sender] += msg.value;
    }

    function withdraw(uint256 amount) public {
        if (busy == false) {
            busy = true;
            if (credit[msg.sender] > amount) {
                msg.sender.call.value(amount)();
                credit[msg.sender] = credit[msg.sender] - amount;
            }
            busy = false;
        }
    }
}
