// SAILFISH reentrancy false positive (TokenVesting.claim): the claimed amount is computed
// from the grant and recorded in it before the transfer, so a reentrant claim() sees it
// claimed and adds nothing; the total after the call adds what this claim recorded. In
// Late.claim() the grant is recorded after the transfer
pragma solidity 0.8.28;

interface IToken {
    function transfer(address to, uint256 amount) external returns (bool);
}

contract Vesting {
    mapping(address => uint256) vested;
    mapping(address => uint256) claimed;
    uint256 circulating;
    IToken token;

    function claim() external {
        uint256 amount = vested[msg.sender] - claimed[msg.sender];
        claimed[msg.sender] = claimed[msg.sender] + amount;
        token.transfer(msg.sender, amount);
        circulating += amount;
    }
}

contract Late {
    mapping(address => uint256) vested;
    mapping(address => uint256) claimed;
    uint256 circulating;
    IToken token;

    function claim() external {
        uint256 amount = vested[msg.sender] - claimed[msg.sender];
        token.transfer(msg.sender, amount);
        claimed[msg.sender] = claimed[msg.sender] + amount;
        circulating += amount;
    }
}
