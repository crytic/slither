pragma solidity ^0.5.0;

contract Splitter {
    mapping(address => uint256) allowance;
    address payable beneficiary;
    address owner;
    uint256 refundAmount;

    constructor() public {
        owner = msg.sender;
    }

    function grant(address user, uint256 amount) public {
        allowance[user] = amount;
    }

    function setBeneficiary(address payable to) public {
        beneficiary = to;
    }

    function setRefund(uint256 amount) public {
        require(msg.sender == owner);
        refundAmount = amount;
    }

    // Should be detected: anyone can change the amount first
    function claim() public {
        msg.sender.transfer(allowance[msg.sender]);
    }

    // Should be detected: anyone can change the receiver first
    function pay(uint256 amount) public {
        if (beneficiary != address(0)) {
            beneficiary.transfer(amount);
        }
    }

    // Should not be detected: only the owner can change the refund
    function refund() public {
        msg.sender.transfer(refundAmount);
    }
}
