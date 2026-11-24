// SAILFISH benign write after the call: the flag written after the call is never read before it
// @benchmark-solc 0.4.24
// @benchmark-class same-function
// @benchmark-expect none
pragma solidity ^0.4.24;

contract Wallet {
    mapping(address => uint256) credit;
    mapping(address => uint256) lastOk;

    function lastWithdrawOk(address who) public view returns (uint256) {
        return lastOk[who];
    }

    function deposit() public payable {
        credit[msg.sender] += msg.value;
    }

    function withdraw(uint256 amount) public {
        lastOk[msg.sender] = 0;
        if (credit[msg.sender] > amount) {
            credit[msg.sender] = credit[msg.sender] - amount;
            if (!msg.sender.call.value(amount)()) {
                revert();
            } else {
                lastOk[msg.sender] = 1;
            }
        }
    }
}
