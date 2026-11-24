// Delegate-based reentrancy through a public library function (DELEGATECALL)
// @benchmark-solc 0.8.28
// @benchmark-class library
// @benchmark-expect reentrancy-no-eth Bank.redeem points
pragma solidity 0.8.28;

interface IRewards {
    function notify(address user, uint256 amount) external;
}

library Notifier {
    function notifyUser(IRewards rewards, address user, uint256 amount) public {
        rewards.notify(user, amount);
    }
}

contract Bank {
    mapping(address => uint256) points;
    IRewards public rewards;

    function redeem() external {
        uint256 amount = points[msg.sender];
        Notifier.notifyUser(rewards, msg.sender, amount);
        points[msg.sender] = 0;
    }
}
