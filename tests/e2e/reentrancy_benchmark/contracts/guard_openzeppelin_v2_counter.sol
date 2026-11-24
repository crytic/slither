// OpenZeppelin 2.x ReentrancyGuard: a counter checked unchanged after the body
// @benchmark-solc 0.5.17
// @benchmark-class guard
// @benchmark-expect none
pragma solidity ^0.5.0;

contract ReentrancyGuard {
    uint256 private _guardCounter;

    constructor() internal {
        _guardCounter = 1;
    }

    modifier nonReentrant() {
        _guardCounter += 1;
        uint256 localCounter = _guardCounter;
        _;
        require(localCounter == _guardCounter, "ReentrancyGuard: reentrant call");
    }
}

contract Vault is ReentrancyGuard {
    mapping(address => uint256) balances;

    function deposit() external payable nonReentrant {
        balances[msg.sender] += msg.value;
    }

    function withdraw(uint256 amount) external nonReentrant {
        uint256 balance = balances[msg.sender];
        require(balance >= amount);
        (bool ok, ) = msg.sender.call.value(amount)("");
        require(ok);
        balances[msg.sender] = balance - amount;
    }
}
