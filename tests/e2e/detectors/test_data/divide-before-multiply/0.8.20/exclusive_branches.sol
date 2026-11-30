pragma solidity 0.8.20;

library Math {
    function div(uint256 a, uint256 b) internal pure returns (uint256) { return a / b; }
    function mul(uint256 a, uint256 b) internal pure returns (uint256) { return a * b; }
}

// crytic/slither#844: a division in one branch does not flow to a multiplication in the other
contract Rewards {
    using Math for uint256;

    uint256 public constant DURATION = 7 days;
    uint256 public finish;
    uint256 public rate;
    uint256 public leftover;

    function topUp(uint256 reward) external {
        if (block.timestamp >= finish) {
            rate = reward.div(DURATION);
        } else {
            leftover = (finish - block.timestamp).mul(rate);
        }
        finish = block.timestamp + DURATION;
    }

    function topUpOperators(uint256 reward) external {
        if (block.timestamp >= finish) {
            rate = reward / DURATION;
        } else {
            leftover = (finish - block.timestamp) * rate;
        }
    }

    function bad(uint256 a, uint256 b, uint256 c) external pure returns (uint256) {
        uint256 q = a / b;
        return q * c;
    }
}
