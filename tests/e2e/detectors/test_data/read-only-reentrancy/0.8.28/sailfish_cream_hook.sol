// SAILFISH App. II-A (CREAM/AMP, same-function): the trusted token's transfer hook calls the
// receiver, and the debt is recorded after it, so a reentrant borrow() checks a stale debt
pragma solidity 0.8.28;

interface IHookToken {
    function transfer(address to, uint256 amount) external returns (bool);
}

contract Market {
    mapping(address => uint256) debt;
    mapping(address => uint256) collateral;
    IHookToken immutable token;

    constructor(IHookToken t) {
        token = t;
    }

    function borrow(uint256 amount) external {
        require(debt[msg.sender] + amount <= collateral[msg.sender]);
        token.transfer(msg.sender, amount);
        debt[msg.sender] += amount;
    }

    function deposit() external payable {
        collateral[msg.sender] += msg.value;
    }
}
