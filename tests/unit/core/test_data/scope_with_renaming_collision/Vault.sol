// SPDX-License-Identifier: MIT
pragma solidity ^0.8.27;

import { Errors as ErrorsA } from "./ErrorsA.sol";
import { Errors as ErrorsB } from "./ErrorsB.sol";

library Errors {
    error Unrelated();
}

contract Vault {
    mapping(address => uint256) public balances;

    function check(bool cond) external view {
        require(cond, ErrorsA.NotOwner(msg.sender));
    }

    function pause() external pure {
        revert ErrorsB.Paused();
    }

    function withdraw() external {
        uint256 amount = balances[msg.sender];
        require(amount > 0, ErrorsA.NotOwner(msg.sender));
        (bool ok, ) = msg.sender.call{value: amount}("");
        require(ok);
        balances[msg.sender] = 0;
    }
}
