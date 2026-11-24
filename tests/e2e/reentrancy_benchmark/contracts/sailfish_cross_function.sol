// SAILFISH cross-function benign and malicious pairs: only (claimAll, move) is exploitable; the claimed flag blocks reentering claimAll and claimOnce
// @benchmark-solc 0.4.24
// @benchmark-class cross-function
// @benchmark-expect reentrancy-eth Rewards.claimAll amounts
// @benchmark-expect transaction-order-dependence Rewards.claimAll amounts
// @benchmark-expect transaction-order-dependence Rewards.claimOnce amounts
// TOD: move(to) lets another user overwrite the amount a claim pays
pragma solidity ^0.4.24;

contract Rewards {
    mapping(address => uint256) amounts;
    mapping(address => bool) claimed;

    function fund() public payable {
        if (msg.value > 0) {
            amounts[msg.sender] = amounts[msg.sender] + msg.value;
        }
    }

    function claimAll() public {
        uint256 amount = amounts[msg.sender];
        if (amount > 0 && !claimed[msg.sender]) {
            claimed[msg.sender] = true;
            msg.sender.call.value(amount)("");
            amounts[msg.sender] = 0;
        }
    }

    function move(address to) public {
        if (amounts[msg.sender] > 0) {
            amounts[to] = amounts[msg.sender];
            amounts[msg.sender] = 0;
        }
    }

    function claimOnce() public {
        if (!claimed[msg.sender]) {
            claimed[msg.sender] = true;
            uint256 amount = amounts[msg.sender];
            amounts[msg.sender] = 0;
            msg.sender.transfer(amount);
        }
    }
}
