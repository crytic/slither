// SPDX-License-Identifier: MIT
pragma solidity ^0.8.27;
import { Errors as ErrorsLib } from "./Lib.sol";
library Errors { error Unrelated(); }
contract Vault {
    mapping(address => uint256) public balances;
    function deposit() external payable { balances[msg.sender] += msg.value; }
    function withdraw() external {
        uint256 amount = balances[msg.sender];
        require(amount > 0, ErrorsLib.NotOwner(msg.sender));
        (bool ok, ) = msg.sender.call{value: amount}("");
        require(ok);
        balances[msg.sender] = 0;
    }
}
