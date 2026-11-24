// transfer, send and a call with a 2300 gas stipend cannot reenter to change state
// @benchmark-solc 0.8.28
// @benchmark-class gas-limit
// @benchmark-expect none
pragma solidity 0.8.28;

contract Vault {
    mapping(address => uint256) balances;

    function deposit() external payable {
        balances[msg.sender] += msg.value;
    }

    function withdrawTransfer() external {
        uint256 balance = balances[msg.sender];
        payable(msg.sender).transfer(balance);
        balances[msg.sender] = 0;
    }

    function withdrawSend() external {
        uint256 balance = balances[msg.sender];
        require(payable(msg.sender).send(balance));
        balances[msg.sender] = 0;
    }

    function withdrawStipend() external {
        uint256 balance = balances[msg.sender];
        (bool ok, ) = msg.sender.call{value: balance, gas: 2300}("");
        require(ok);
        balances[msg.sender] = 0;
    }
}
