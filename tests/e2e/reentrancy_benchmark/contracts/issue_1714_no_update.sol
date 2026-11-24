// crytic/slither#1714: the balance is never updated, which is a bug but not a reentrancy
// @benchmark-solc 0.8.28
// @benchmark-class same-function
// @benchmark-expect none
pragma solidity 0.8.28;

contract EtherStore {
    mapping(address => uint256) balance;

    function deposit() external payable {
        balance[msg.sender] = balance[msg.sender] + msg.value;
    }

    function withdraw() external {
        uint256 bal = balance[msg.sender];
        require(bal > 0);
        (bool sent, ) = msg.sender.call{value: bal}("");
        require(sent, "Failed to send ether");
    }
}
