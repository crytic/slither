contract Pool {
    uint256 public totalShares;
    uint256 public reserve;
    mapping(address => uint256) shares;
    bool locked;

    modifier lock() {
        require(!locked);
        locked = true;
        _;
        locked = false;
    }

    // Should be detected with withdraw: the price is stale during the call
    function price() external view returns (uint256) {
        return reserve * 1e18 / totalShares;
    }

    function deposit() external payable lock {
        uint256 minted = totalShares == 0 ? msg.value : msg.value * totalShares / reserve;
        shares[msg.sender] += minted;
        totalShares += minted;
        reserve += msg.value;
    }

    function withdraw(uint256 amount) external lock {
        uint256 currentReserve = reserve;
        uint256 value = amount * currentReserve / totalShares;
        shares[msg.sender] -= amount;
        totalShares -= amount;
        (bool ok, ) = msg.sender.call{value: value}("");
        require(ok);
        reserve = currentReserve - value;
    }
}

contract GuardedPool {
    uint256 totalShares;
    uint256 reserve;
    mapping(address => uint256) shares;
    bool locked;

    modifier lock() {
        require(!locked);
        locked = true;
        _;
        locked = false;
    }

    // Should not be detected: the view reverts while the lock is held
    function price() external view returns (uint256) {
        require(!locked);
        return reserve * 1e18 / totalShares;
    }

    function withdraw(uint256 amount) external lock {
        uint256 currentReserve = reserve;
        uint256 value = amount * currentReserve / totalShares;
        shares[msg.sender] -= amount;
        totalShares -= amount;
        (bool ok, ) = msg.sender.call{value: value}("");
        require(ok);
        reserve = currentReserve - value;
    }
}
