// crytic/slither#735: a write after the call is a benign reentrancy only if the function can
// be reentered; Locked.ping() holds a lock every state-changing function checks
pragma solidity 0.8.28;

interface IHook {
    function hook() external;
}

contract Locked {
    bool locked;
    uint256 counter;

    modifier lock() {
        require(!locked);
        locked = true;
        _;
        locked = false;
    }

    function ping(IHook hook) external lock {
        hook.hook();
        counter += 1;
    }
}

contract Unlocked {
    uint256 counter;

    function ping(IHook hook) external {
        hook.hook();
        counter += 1;
    }
}
