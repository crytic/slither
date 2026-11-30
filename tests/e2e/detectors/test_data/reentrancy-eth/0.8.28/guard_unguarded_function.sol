// Cross-function reentrancy past a ReentrancyGuard held in internal helpers: withdraw() and
// deposit() are locked, the unguarded sweep() reads the pending amount withdraw() restores
// after the call
pragma solidity 0.8.28;

abstract contract ReentrancyGuard {
    uint256 private constant NOT_ENTERED = 1;
    uint256 private constant ENTERED = 2;
    uint256 private status;

    error Reentrant();

    constructor() {
        status = NOT_ENTERED;
    }

    modifier nonReentrant() {
        enter();
        _;
        status = NOT_ENTERED;
    }

    function enter() private {
        if (status == ENTERED) revert Reentrant();
        status = ENTERED;
    }
}

interface IERC20 {
    function transfer(address to, uint256 amount) external returns (bool);
}

contract Vault is ReentrancyGuard {
    mapping(address => uint256) balances;
    uint256 pending;
    IERC20 immutable token;

    constructor(IERC20 t) {
        token = t;
    }

    function withdraw(uint256 amount) external nonReentrant {
        balances[msg.sender] -= amount;
        pending += amount;
        token.transfer(msg.sender, amount);
        pending -= amount;
    }

    function deposit(uint256 amount) external nonReentrant {
        balances[msg.sender] += amount;
    }

    function sweep() external {
        if (pending == 0) balances[address(this)] = 0;
    }
}
