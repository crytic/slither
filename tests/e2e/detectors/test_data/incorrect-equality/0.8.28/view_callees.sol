pragma solidity 0.8.28;

// crytic/slither#3041: a view function only called externally decides no state change
contract ViewCallees {
    uint256 public immutable deployBlock;
    uint256 public deadline;
    bool public released;

    constructor() {
        deployBlock = block.number;
    }

    function isDeployBlock() external view returns (bool) {
        return block.number == deployBlock;
    }

    // Called by withdraw, which changes the state: still reported
    function _isExpired() internal view returns (bool) {
        return block.timestamp == deadline;
    }

    function withdraw() external {
        if (_isExpired()) {
            released = true;
        }
    }
}

// A library's view function called by a state-changing function of another contract
library Clock {
    function isNow(uint256 t) internal view returns (bool) {
        return t == block.timestamp;
    }
}

contract UsesClock {
    uint256 public last;

    function tick(uint256 t) external {
        if (Clock.isNow(t)) {
            last = t;
        }
    }
}
