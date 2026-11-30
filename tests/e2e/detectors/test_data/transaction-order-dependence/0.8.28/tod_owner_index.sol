// SAILFISH false positives (Parity-style Wallet): owners are found by index,
// `ownerIndex[msg.sender] != 0`, in a table only owners and the constructor write; an
// attacker's index is zero. In IndexClub anyone registers an index
pragma solidity 0.8.28;

contract IndexWallet {
    mapping(address => uint256) ownerIndex;
    uint256 owners;
    uint256 limit;

    modifier onlyOwner() {
        require(ownerIndex[msg.sender] != 0);
        _;
    }

    constructor() {
        owners = 1;
        ownerIndex[msg.sender] = 1;
    }

    function addOwner(address owner) external onlyOwner {
        owners += 1;
        ownerIndex[owner] = owners;
    }

    function setLimit(uint256 newLimit) external onlyOwner {
        limit = newLimit;
    }

    function pay(address payable to) external onlyOwner {
        to.transfer(limit);
    }
}

contract IndexClub {
    mapping(address => uint256) ownerIndex;
    uint256 limit;

    modifier onlyOwner() {
        require(ownerIndex[msg.sender] != 0);
        _;
    }

    function register() external {
        ownerIndex[msg.sender] = 1;
    }

    function setLimit(uint256 newLimit) external onlyOwner {
        limit = newLimit;
    }

    function pay(address payable to) external onlyOwner {
        to.transfer(limit);
    }
}
