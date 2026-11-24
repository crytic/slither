// SAILFISH TOD receiver: anyone can change who is paid
// @benchmark-solc 0.5.17
// @benchmark-class tod
// @benchmark-expect transaction-order-dependence Payer.pay beneficiary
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
