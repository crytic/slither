// SAILFISH Fig. 18 (owner-only TOD, a SAILFISH and Securify false positive): only the
// developer withdraws, so front-running donate() cannot redirect or lower a payment to an
// attacker
pragma solidity 0.8.28;

contract Donations {
    address developer;
    uint256 donations;

    constructor() {
        developer = msg.sender;
    }

    function donate(uint256 amount) external payable {
        donations += amount;
    }

    function withdraw(address payable to) external {
        require(msg.sender == developer);
        to.transfer(donations);
    }
}
