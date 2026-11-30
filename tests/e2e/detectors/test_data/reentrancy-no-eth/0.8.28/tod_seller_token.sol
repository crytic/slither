// SAILFISH TOD (EscrowExchange, labelled TOD): the seller is paid only if the token the
// seller registered transfers, and the seller can register another token (one that only
// returns true) after seeing the purchase; FixedEscrow's token is set once by its owner
pragma solidity 0.8.28;

interface IToken {
    function transferFrom(address from, address to, uint256 amount) external returns (bool);
}

contract Escrow {
    struct Sale {
        IToken token;
        uint256 price;
    }

    mapping(address => Sale) sales;

    function offer(IToken token, uint256 price) external {
        sales[msg.sender] = Sale(token, price);
    }

    function buy(address payable seller) external payable {
        IToken token = sales[seller].token;
        uint256 amount = msg.value / sales[seller].price;
        if (token.transferFrom(seller, msg.sender, amount)) {
            seller.transfer(msg.value);
        } else {
            revert();
        }
    }
}

contract FixedEscrow {
    address owner;
    IToken token;
    uint256 price;

    constructor() {
        owner = msg.sender;
    }

    function configure(IToken newToken, uint256 newPrice) external {
        require(msg.sender == owner);
        token = newToken;
        price = newPrice;
    }

    function buy(address payable seller) external payable {
        if (token.transferFrom(seller, msg.sender, msg.value / price)) {
            seller.transfer(msg.value);
        } else {
            revert();
        }
    }
}
