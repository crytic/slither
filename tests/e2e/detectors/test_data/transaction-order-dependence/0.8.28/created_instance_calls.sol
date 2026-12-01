// SAILFISH benchmark crowdsales (AmbrosusSale, DrivrCrowdsale): the token is created by the
// sale, so a call to it runs the token's code, which calls nothing back; HookSale's token
// calls the buyer's hook, so its sale is reentrant
pragma solidity 0.8.28;

interface IBuyerHook {
    function onMint(uint256 amount) external;
}

contract Token {
    mapping(address => uint256) public balances;

    function mint(address to, uint256 amount) external {
        balances[to] += amount;
    }
}

contract HookToken {
    mapping(address => uint256) public balances;

    function mint(address to, uint256 amount) external {
        balances[to] += amount;
        IBuyerHook(to).onMint(amount);
    }
}

contract Sale {
    Token public token;
    uint256 sold;
    uint256 cap;

    constructor() {
        token = createToken();
        cap = 1000;
    }

    function createToken() internal returns (Token) {
        return new Token();
    }

    function buy(uint256 amount) external {
        uint256 total = sold + amount;
        require(total <= cap);
        token.mint(msg.sender, amount);
        sold = total;
    }
}

contract HookSale {
    HookToken public token;
    uint256 sold;
    uint256 cap;

    constructor() {
        token = new HookToken();
        cap = 1000;
    }

    function buy(uint256 amount) external {
        uint256 total = sold + amount;
        require(total <= cap);
        token.mint(msg.sender, amount);
        sold = total;
    }
}
