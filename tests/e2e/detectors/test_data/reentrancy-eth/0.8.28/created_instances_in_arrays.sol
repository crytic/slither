// SAILFISH reentrancy false positive (PoolManager): the pools are created by the manager and
// kept in an array, so a call to one, read into a local, runs the pool's code, which calls
// nothing back; Registry keeps pools anyone adds, so its calls can reenter
pragma solidity 0.8.28;

contract Pool {
    uint256 public players;

    function addPlayer(uint256 count) external {
        players += count;
    }
}

contract Manager {
    Pool[] pools;
    uint256 tickets;

    function open() external {
        pools.push(new Pool());
    }

    function replace(uint256 i) external {
        pools[i] = new Pool();
    }

    function buy(uint256 i, uint256 count) external {
        Pool pool = pools[i];
        uint256 sold = tickets;
        pool.addPlayer(count);
        tickets = sold + count;
    }
}

contract Registry {
    Pool[] pools;
    uint256 tickets;

    function add(Pool pool) external {
        pools.push(pool);
    }

    function buy(uint256 i, uint256 count) external {
        Pool pool = pools[i];
        uint256 sold = tickets;
        pool.addPlayer(count);
        tickets = sold + count;
    }
}
