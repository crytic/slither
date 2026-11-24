// The internal helper updates the state before its call (checks-effects-interactions), or the caller reads nothing it writes
// @benchmark-solc 0.8.28
// @benchmark-class internal-call
// @benchmark-expect none
pragma solidity 0.8.28;

contract Bank {
    mapping(address => uint256) balances;
    uint256 public payouts;

    function deposit() external payable {
        balances[msg.sender] += msg.value;
    }

    function withdraw() external {
        _withdraw(msg.sender);
    }

    function _withdraw(address user) internal {
        uint256 amount = balances[user];
        balances[user] = 0;
        (bool ok, ) = user.call{value: amount}("");
        require(ok);
    }

    function count() external {
        _payAndCount(msg.sender);
    }

    function _payAndCount(address user) internal {
        (bool ok, ) = user.call("");
        require(ok);
        payouts = 1;
    }
}
