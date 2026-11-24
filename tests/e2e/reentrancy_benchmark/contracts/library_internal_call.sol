// Delegate-based reentrancy through an internal library function
// @benchmark-solc 0.8.28
// @benchmark-class library
// @benchmark-expect reentrancy-eth Bank.withdraw credit
pragma solidity 0.8.28;

library Payments {
    function pay(address to, uint256 amount) internal {
        (bool ok, ) = to.call{value: amount}("");
        require(ok, "payment failed");
    }
}

contract Bank {
    mapping(address => uint256) credit;

    function deposit() external payable {
        credit[msg.sender] += msg.value;
    }

    function withdraw() external {
        uint256 amount = credit[msg.sender];
        Payments.pay(msg.sender, amount);
        credit[msg.sender] = 0;
    }
}
