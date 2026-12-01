// SAILFISH TOD false positive (Gnosis MultiSigWallet): `ownerExists(msg.sender)` passes the
// caller to the modifier, which checks the owners table only the wallet itself extends;
// JoinWallet's table anyone joins
pragma solidity 0.8.28;

contract Wallet {
    mapping(address => bool) isOwner;
    uint256 limit;

    modifier onlyWallet() {
        require(msg.sender == address(this));
        _;
    }

    modifier ownerExists(address owner) {
        require(isOwner[owner]);
        _;
    }

    constructor(address[] memory owners) {
        for (uint256 i = 0; i < owners.length; i++) {
            isOwner[owners[i]] = true;
        }
    }

    function addOwner(address owner) external onlyWallet {
        isOwner[owner] = true;
    }

    function setLimit(uint256 newLimit) external ownerExists(msg.sender) {
        limit = newLimit;
    }

    function pay(address payable to) external ownerExists(msg.sender) {
        to.transfer(limit);
    }
}

contract JoinWallet {
    mapping(address => bool) isOwner;
    uint256 limit;

    modifier ownerExists(address owner) {
        require(isOwner[owner]);
        _;
    }

    function join() external {
        isOwner[msg.sender] = true;
    }

    function setLimit(uint256 newLimit) external ownerExists(msg.sender) {
        limit = newLimit;
    }

    function pay(address payable to) external ownerExists(msg.sender) {
        to.transfer(limit);
    }
}
