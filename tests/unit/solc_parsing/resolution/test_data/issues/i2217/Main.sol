// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.17;

import {Order as SimpleOrder} from "./base/Orders.sol";
import {Order} from "./structs/Structs.sol";

// Two structs named Order, built with named arguments in another order than their fields
contract Book {
    function take(uint256 a) external view returns (Order memory o, SimpleOrder memory s) {
        o = Order({bid: true, maker: msg.sender, amount: a});
        s = SimpleOrder({price: a, trader: msg.sender});
    }
}
