// SAILFISH inter-contract reentrancy: the token's transferFrom can call back before the balance is reduced
// @benchmark-solc 0.6.12
// @benchmark-class cross-contract
// @benchmark-expect reentrancy-no-eth Market.sell held
pragma solidity ^0.6.0;

interface IToken {
    function transferFrom(address from, address to, uint256 amount) external returns (bool);
}

contract Market {
    IToken token = IToken(0xC4e8A9D47000Ab8E59c7031e311762c68215e467);
    mapping(address => uint256) held;
    uint256 public price;

    function sell(address payable to, uint256 count) public {
        uint256 value = count * 1000 / price;
        address payable recipient = to == address(0) ? msg.sender : to;
        require(held[msg.sender] >= count);
        token.transferFrom(msg.sender, address(this), count);
        held[msg.sender] = held[msg.sender] - count;
        recipient.transfer(value);
    }
}
