// SAILFISH Fig. 15 (TOD-amount): the reward depends on the pools that bet() writes; transfer
// forwards only the stipend, so there is no reentrancy
pragma solidity 0.8.28;

contract Bet {
    mapping(address => uint256) stakes;
    mapping(bool => uint256) pools;

    function bet(bool side, uint256 amount) external {
        stakes[msg.sender] = amount;
        pools[side] = pools[side] + amount;
    }

    function settle(bool side) external {
        uint256 reward = (stakes[msg.sender] * pools[!side]) / pools[side];
        uint256 total = reward + stakes[msg.sender];
        pools[!side] = pools[!side] - reward;
        payable(msg.sender).transfer(total);
    }
}
