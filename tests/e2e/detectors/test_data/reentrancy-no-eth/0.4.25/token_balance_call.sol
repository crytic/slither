// Before solc 0.5 a balanceOf not declared constant is compiled as a CALL that can call
// back: what it returns is the balance after those calls, not a read before them
pragma solidity 0.4.25;

interface Token {
    function balanceOf(address account) external returns (uint256);
    function transfer(address to, uint256 amount) external returns (bool);
    function transferFrom(address from, address to, uint256 amount) external returns (bool);
}

contract TimedVault {
    Token token;
    address beneficiary;
    uint256 amountOfTokens;

    constructor(Token asset, address to) public {
        token = asset;
        beneficiary = to;
    }

    function release() external {
        amountOfTokens = token.balanceOf(this);
        token.transfer(beneficiary, amountOfTokens);
    }
}

// The balance read by the first call is stale at the second: a nested deposit during
// transferFrom is counted again
contract DeltaVault {
    Token token;
    mapping(address => uint256) credit;

    constructor(Token asset) public {
        token = asset;
    }

    function deposit(uint256 amount) external {
        uint256 start = token.balanceOf(this);
        token.transferFrom(msg.sender, this, amount);
        credit[msg.sender] += token.balanceOf(this) - start;
    }
}
