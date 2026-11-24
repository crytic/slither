// SAILFISH single-function reentrancy: the balance is paid before it is cleared
// @benchmark-solc 0.4.24
// @benchmark-class same-function
// @benchmark-expect reentrancy-eth Wallet.withdraw credit
pragma solidity ^0.4.24;

contract Wallet {
    mapping(address => uint256) credit;

    function balanceOf(address who) public view returns (uint256) {
        return credit[who];
    }

    function deposit() public payable {
        credit[msg.sender] += msg.value;
    }

    function withdraw() public {
        if (!msg.sender.call.value(credit[msg.sender])()) {
            revert();
        }
        credit[msg.sender] = 0;
    }
}
