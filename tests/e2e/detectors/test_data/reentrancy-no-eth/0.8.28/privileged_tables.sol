// SAILFISH TOD false positives (Gnosis MultiSigWalletWithDailyLimit, E93): a table of owners
// that only owners extend, or an owner fixed as a literal address, is privileged; anyone
// joins OpenClub's table, so its payment depends on a limit an attacker can set first
pragma solidity 0.8.28;

contract Club {
    mapping(address => bool) isOwner;
    uint256 limit;

    constructor(address[] memory owners) {
        for (uint256 i = 0; i < owners.length; i++) {
            isOwner[owners[i]] = true;
        }
    }

    function addOwner(address owner) external {
        require(isOwner[msg.sender]);
        isOwner[owner] = true;
    }

    function setLimit(uint256 newLimit) external {
        require(isOwner[msg.sender]);
        limit = newLimit;
    }

    function setLimitByAdmin(uint256 newLimit) external {
        require(msg.sender == address(0x1d3B2638a7cC9f2CB3D298A3DA7a90B67E5506ed));
        limit = newLimit;
    }

    function pay(address payable to) external {
        require(isOwner[msg.sender]);
        to.transfer(limit);
    }
}

contract OpenClub {
    mapping(address => bool) isOwner;
    uint256 limit;

    function join() external {
        isOwner[msg.sender] = true;
    }

    function setLimit(uint256 newLimit) external {
        require(isOwner[msg.sender]);
        limit = newLimit;
    }

    function pay(address payable to) external {
        require(isOwner[msg.sender]);
        to.transfer(limit);
    }
}
