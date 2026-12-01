// SAILFISH TOD (testingToken, labelled TOD): the buyer pays the price the seller asked, and
// is credited the tokens the seller offers, which the seller can lower after seeing the
// purchase; FixedRate credits an amount only the owner sets
pragma solidity 0.8.28;

contract Market {
    mapping(address => uint256) balanceOf;
    mapping(address => uint256) weiWanted;
    mapping(address => uint256) tokensOffered;

    function offer(uint256 weiAmount, uint256 tokens) external {
        weiWanted[msg.sender] = weiAmount;
        tokensOffered[msg.sender] = tokens;
    }

    function accept(address payable seller) external payable {
        require(msg.value == weiWanted[seller]);
        require(balanceOf[seller] >= tokensOffered[seller]);
        seller.transfer(msg.value);
        balanceOf[seller] -= tokensOffered[seller];
        balanceOf[msg.sender] += tokensOffered[seller];
    }
}

contract FixedRate {
    address payable owner;
    uint256 rate;
    mapping(address => uint256) balanceOf;

    constructor() {
        owner = payable(msg.sender);
    }

    function setRate(uint256 newRate) external {
        require(msg.sender == owner);
        rate = newRate;
    }

    function buy() external payable {
        owner.transfer(msg.value);
        balanceOf[msg.sender] += msg.value * rate;
    }
}
