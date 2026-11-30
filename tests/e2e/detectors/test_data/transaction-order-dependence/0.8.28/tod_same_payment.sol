// SAILFISH TOD false positive (OpenZeppelin 1.x RefundVault): refund(investor) zeroes the
// deposit it pays to the investor, so anyone running it first makes the same payment;
// Pot.take() pays the caller, so a front-runner takes the pot instead
pragma solidity 0.8.28;

contract Vault {
    mapping(address => uint256) deposited;

    function deposit(address investor) external payable {
        deposited[investor] += msg.value;
    }

    function refund(address payable investor) external {
        uint256 value = deposited[investor];
        deposited[investor] = 0;
        investor.transfer(value);
    }
}

contract Pot {
    uint256 pot;

    function fill() external payable {
        pot += msg.value;
    }

    function take() external {
        uint256 value = pot;
        pot = 0;
        payable(msg.sender).transfer(value);
    }
}
