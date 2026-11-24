// crytic/slither#2544: ether sent and balance cleared in an internal helper; withdrawSafe() clears it first
// @benchmark-solc 0.8.28
// @benchmark-class internal-call
// @benchmark-expect reentrancy-eth Bank.withdraw balances
pragma solidity 0.8.28;

contract Bank {
    mapping(address => uint256) balances;

    function deposit() external payable {
        balances[msg.sender] += msg.value;
    }

    function withdraw() external {
        uint256 amount = balances[msg.sender];
        require(amount > 0);
        _send(amount);
    }

    function withdrawSafe() external {
        uint256 amount = balances[msg.sender];
        require(amount > 0);
        balances[msg.sender] = 0;
        _pay(amount);
    }

    function _send(uint256 amount) internal {
        (bool ok, ) = msg.sender.call{value: amount}("");
        require(ok);
        balances[msg.sender] = 0;
    }

    function _pay(uint256 amount) internal {
        (bool ok, ) = msg.sender.call{value: amount}("");
        require(ok);
    }
}
