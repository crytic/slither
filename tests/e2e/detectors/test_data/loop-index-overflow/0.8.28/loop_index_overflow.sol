pragma solidity 0.8.28;

contract LoopIndexOverflow {
    mapping(address => uint256) rewards;

    // crytic/slither#1237: with 256 users, i++ overflows
    function bad0(address[] calldata users, uint256[] calldata amounts) external {
        for (uint8 i = 0; i < users.length; i++) {
            rewards[users[i]] += amounts[i];
        }
    }

    function bad1(address[] calldata users) external {
        uint16 i = 0;
        while (users.length > i) {
            rewards[users[i]] += 1;
            i++;
        }
    }

    function good0(address[] calldata users) external {
        for (uint256 i = 0; i < users.length; i++) {
            rewards[users[i]] += 1;
        }
    }

    // A bound other than a length is the caller's choice
    function good1(address[] calldata users, uint8 n) external {
        for (uint8 i = 0; i < n; i++) {
            rewards[users[i]] += 1;
        }
    }
}
