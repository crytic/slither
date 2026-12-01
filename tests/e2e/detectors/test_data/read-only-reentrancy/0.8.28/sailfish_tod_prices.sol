// SAILFISH App. II-A (TOD-amount): a sale pays out against the total supply, which another
// trader's purchase raises first; the owner's price change is privileged and not reported
pragma solidity 0.8.28;

contract OwnerPrice {
    address owner;
    uint256 price;

    constructor() {
        owner = msg.sender;
    }

    function setPrice(uint256 newPrice) external {
        require(msg.sender == owner);
        price = newPrice;
    }

    function buy() external payable {
        require(msg.value >= price);
        payable(msg.sender).transfer(msg.value - price);
    }
}

contract SupplyPrice {
    uint256 totalSupply;
    mapping(address => uint256) balances;

    function buy() external payable {
        balances[msg.sender] += msg.value;
        totalSupply += msg.value;
    }

    function sell(uint256 amount) external {
        balances[msg.sender] -= amount;
        payable(msg.sender).transfer((amount * 1e18) / (totalSupply + 1));
    }
}
