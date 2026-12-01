// SAILFISH false positive (CrowdSale 0x87e06a78): the ether refunded depends on the tokens
// left for sale, which another buyer lowers first. A token's balances order the token's
// transfers: the refund is computed from what this buyer received
pragma solidity 0.4.24;

contract Token {
    function balanceOf(address account) public constant returns (uint256);
    function transfer(address to, uint256 amount) public returns (bool);
}

contract CrowdSale {
    Token token;
    uint256 unitCost;

    constructor(Token sold, uint256 cost) public {
        token = sold;
        unitCost = cost;
    }

    function() public payable {
        uint256 supply = token.balanceOf(this);
        uint256 units = msg.value / unitCost;
        units = supply < units ? supply : units;
        require(units > 0 && token.transfer(msg.sender, units));
        msg.sender.transfer(msg.value - units * unitCost);
    }
}
