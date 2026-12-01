// crytic/slither#1566: a deposit credits what its token balance grew by across transferFrom.
// A token calling back during the transfer (an ERC777 hook, a malicious token) lets a nested
// deposit grow the balance too, and the outer deposit counts that growth again
pragma solidity 0.8.28;

interface IERC20 {
    function balanceOf(address account) external view returns (uint256);
    function transfer(address to, uint256 amount) external returns (bool);
    function transferFrom(address from, address to, uint256 amount) external returns (bool);
}

contract DeltaVault {
    IERC20 token;
    mapping(address => uint256) credit;

    constructor(IERC20 asset) {
        token = asset;
    }

    function deposit(uint256 amount) external {
        uint256 start = token.balanceOf(address(this));
        token.transferFrom(msg.sender, address(this), amount);
        credit[msg.sender] += token.balanceOf(address(this)) - start;
    }
}

// The balance read before the call prices the shares minted after it
contract SnapshotPool {
    IERC20 token;
    mapping(address => uint256) shares;

    constructor(IERC20 asset) {
        token = asset;
    }

    function deposit(uint256 amount) external {
        uint256 held = token.balanceOf(address(this));
        token.transferFrom(msg.sender, address(this), amount);
        shares[msg.sender] += held == 0 ? amount : amount * 1e18 / held;
    }
}

// The balance is read after the call only: nothing read before it is stale
contract FreshVault {
    IERC20 token;
    mapping(address => uint256) credit;

    constructor(IERC20 asset) {
        token = asset;
    }

    function deposit(uint256 amount) external {
        token.transferFrom(msg.sender, address(this), amount);
        credit[msg.sender] = token.balanceOf(address(this));
    }
}

interface ISender {
    function tokensToSend(address from, address to, uint256 amount) external;
}

// ERC777-style: the token calls the sender's hook before moving the balances
contract HookToken {
    mapping(address => uint256) public balanceOf;

    function transferFrom(address from, address to, uint256 amount) external returns (bool) {
        ISender(from).tokensToSend(from, to, amount);
        balanceOf[from] -= amount;
        balanceOf[to] += amount;
        return true;
    }
}

contract HookVault {
    HookToken token;
    mapping(address => uint256) credit;

    constructor() {
        token = new HookToken();
    }

    function deposit(uint256 amount) external {
        uint256 start = token.balanceOf(address(this));
        token.transferFrom(msg.sender, address(this), amount);
        credit[msg.sender] += token.balanceOf(address(this)) - start;
    }
}

// The token this vault created makes no call: the transfer cannot reenter
contract PlainToken {
    mapping(address => uint256) public balanceOf;

    function transferFrom(address from, address to, uint256 amount) external returns (bool) {
        balanceOf[from] -= amount;
        balanceOf[to] += amount;
        return true;
    }
}

contract PlainVault {
    PlainToken token;
    mapping(address => uint256) credit;

    constructor() {
        token = new PlainToken();
    }

    function deposit(uint256 amount) external {
        uint256 start = token.balanceOf(address(this));
        token.transferFrom(msg.sender, address(this), amount);
        credit[msg.sender] += token.balanceOf(address(this)) - start;
    }
}

// The balance read before the calls is the token's: the second transfer is no write of the
// forwarder's state after the first
contract Forwarder {
    IERC20 token;

    constructor(IERC20 asset) {
        token = asset;
    }

    function forward(address to, uint256 amount) external {
        require(token.balanceOf(address(this)) == 0);
        token.transferFrom(msg.sender, address(this), amount);
        token.transfer(to, amount);
    }
}
