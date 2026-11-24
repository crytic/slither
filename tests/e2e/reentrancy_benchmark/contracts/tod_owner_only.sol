// The price used to pay can only be changed by the owner, a trusted account
// @benchmark-solc 0.8.28
// @benchmark-class tod
// @benchmark-expect none
pragma solidity 0.8.28;

contract Shop {
    address owner;
    uint256 refundAmount;

    constructor() {
        owner = msg.sender;
    }

    function setRefund(uint256 amount) external {
        require(msg.sender == owner, "not owner");
        refundAmount = amount;
    }

    function refund() external {
        payable(msg.sender).transfer(refundAmount);
    }
}
