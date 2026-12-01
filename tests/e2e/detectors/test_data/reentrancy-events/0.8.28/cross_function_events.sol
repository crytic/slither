pragma solidity 0.8.28;

interface IReceiver {
    function onPayout(uint256 amount) external;
}

// #1482: withdraw is nonReentrant, but the unguarded deposit can run during its call: its
// Deposit event is emitted before withdraw's Withdrawal, out of order
contract Vault {
    bool locked;
    mapping(address => uint256) balances;

    event Deposit(address who, uint256 amount);
    event Withdrawal(address who, uint256 amount);

    modifier nonReentrant() {
        require(!locked);
        locked = true;
        _;
        locked = false;
    }

    function withdraw(IReceiver receiver, uint256 amount) external nonReentrant {
        balances[msg.sender] -= amount;
        receiver.onPayout(amount);
        emit Withdrawal(msg.sender, amount);
    }

    function deposit() external payable {
        balances[msg.sender] += msg.value;
        emit Deposit(msg.sender, msg.value);
    }
}

// Every entry point is guarded: nothing runs during the call
contract GuardedVault {
    bool locked;
    mapping(address => uint256) balances;

    event Deposit(address who, uint256 amount);
    event Withdrawal(address who, uint256 amount);

    modifier nonReentrant() {
        require(!locked);
        locked = true;
        _;
        locked = false;
    }

    function withdraw(IReceiver receiver, uint256 amount) external nonReentrant {
        balances[msg.sender] -= amount;
        receiver.onPayout(amount);
        emit Withdrawal(msg.sender, amount);
    }

    function deposit() external payable nonReentrant {
        balances[msg.sender] += msg.value;
        emit Deposit(msg.sender, msg.value);
    }
}
