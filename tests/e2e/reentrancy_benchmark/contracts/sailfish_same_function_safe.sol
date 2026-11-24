// SAILFISH single-function, not reentrant: the balance is cleared before the call
// @benchmark-solc 0.4.24
// @benchmark-class same-function
// @benchmark-expect none
pragma solidity ^0.4.24;

contract Wallet {
    mapping(address => uint256) credit;

    function deposit() public payable {
        credit[msg.sender] += msg.value;
    }

    function withdraw(uint256 amount) public {
        if (credit[msg.sender] >= amount) {
            amount = credit[msg.sender];
            credit[msg.sender] = 0;
            if (!msg.sender.call.value(amount)()) {
                revert();
            }
        }
    }
}
