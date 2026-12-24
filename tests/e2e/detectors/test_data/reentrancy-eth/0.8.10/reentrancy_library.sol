// SPDX-License-Identifier: MIT
pragma solidity 0.8.10;

library Address {
    function sendValue(address payable recipient, uint256 amount) internal {
        (bool success, ) = recipient.call{value: amount}("");
        require(success, "Address: unable to send value");
    }
}

contract Vault {
    mapping(address => uint256) public balances;

    function deposit() external payable {
        balances[msg.sender] += msg.value;
    }

    // Reentrancy where the ether leaves through a library call.
    // The state update happens after the external call.
    function withdraw() external {
        uint256 amount = balances[msg.sender];
        Address.sendValue(payable(msg.sender), amount);
        balances[msg.sender] = 0;
    }
}
