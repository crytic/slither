pragma solidity 0.8.28;

// Comparing a storage value with 0, its default, checks whether it was ever set
contract UnsetSentinel {
    mapping(uint256 => uint64) extendedDeadlines;
    bool opened;

    // GovernorPreventLateQuorum._tallyUpdated: extend once
    function extend(uint256 id) external {
        if (extendedDeadlines[id] == 0) {
            extendedDeadlines[id] = uint64(block.timestamp + 1 days);
        }
    }

    function eta(uint256 id) public view returns (uint256) {
        return extendedDeadlines[id];
    }

    // GovernorSuperQuorum.state: through a getter of the storage value
    function queue(uint256 id) external {
        require(eta(id) == 0);
        extendedDeadlines[id] = uint64(block.timestamp);
    }

    // A comparison with a value other than 0 is still reported
    function bad0(uint256 id) external {
        require(extendedDeadlines[id] == block.timestamp);
        extendedDeadlines[id] = 0;
    }

    // A balance is not storage: comparing it with 0 is still reported
    function bad1() external {
        if (address(this).balance == 0) {
            opened = true;
        }
    }
}
