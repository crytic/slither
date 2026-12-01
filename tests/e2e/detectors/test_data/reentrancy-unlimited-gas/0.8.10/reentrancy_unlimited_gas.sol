contract Vault {
    mapping(address => uint256) balances;

    event Withdrawn(address user, uint256 amount);

    function deposit() external payable {
        balances[msg.sender] += msg.value;
    }

    // Should be detected: safe only while transfer forwards 2300 gas
    function withdrawTransfer() external {
        payable(msg.sender).transfer(balances[msg.sender]);
        balances[msg.sender] = 0;
        emit Withdrawn(msg.sender, 0);
    }

    // Should be detected: same with a 2300 gas stipend
    function withdrawStipend() external {
        (bool ok, ) = msg.sender.call{value: balances[msg.sender], gas: 2300}("");
        require(ok);
        balances[msg.sender] = 0;
    }
}

contract LockedVault {
    mapping(address => uint256) balances;
    bool locked;

    modifier lock() {
        require(!locked);
        locked = true;
        _;
        locked = false;
    }

    function deposit() external payable lock {
        balances[msg.sender] += msg.value;
    }

    // Should not be detected: the lock blocks reentrancy whatever the gas
    function withdraw() external lock {
        payable(msg.sender).transfer(balances[msg.sender]);
        balances[msg.sender] = 0;
    }
}
