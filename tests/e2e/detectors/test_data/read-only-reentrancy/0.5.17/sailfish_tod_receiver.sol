// SAILFISH TOD receiver: anyone can change who is paid
pragma solidity ^0.5.0;

contract Payer {
    address payable beneficiary;

    constructor(address payable initial) public {
        beneficiary = initial;
    }

    function setBeneficiary(address payable to) public {
        beneficiary = to;
    }

    function pay(uint256 amount) public {
        if (beneficiary != address(0)) {
            beneficiary.transfer(amount);
        }
    }
}
