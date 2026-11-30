// SAILFISH reentrancy false positive (Santiment's SAN token): each lock modifier saves the
// bitmask, sets its bits and restores the saved mask after the body, so restoring it after
// the call releases the lock; Unlocked restores a balance it read before the call
pragma solidity 0.8.28;

interface IModule {
    function attach(address token) external;
}

contract Locks {
    uint256 private bitlocks = 0;
    uint256 private counter;

    modifier noReentrancy(uint256 mask) {
        uint256 locks = bitlocks;
        require(locks & mask == 0);
        bitlocks |= mask;
        _;
        bitlocks = locks;
    }

    modifier noAnyReentrancy() {
        uint256 locks = bitlocks;
        require(locks == 0);
        bitlocks = type(uint256).max;
        _;
        bitlocks = locks;
    }

    function attach(IModule module) external noAnyReentrancy {
        module.attach(address(this));
    }

    function bump(IModule module) external noReentrancy(1) {
        module.attach(address(this));
        counter += 1;
    }
}

contract Unlocked {
    uint256 private balance;

    function deposit() external payable {
        balance += msg.value;
    }

    function touch(IModule module) external {
        uint256 saved = balance;
        module.attach(address(this));
        balance = saved;
    }
}
