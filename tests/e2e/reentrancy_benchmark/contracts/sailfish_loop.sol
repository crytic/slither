// SAILFISH loop bound: the call only happens in the fourth iteration
// @benchmark-solc 0.5.17
// @benchmark-class loop
// @benchmark-expect reentrancy-eth Faucet.drip pool
// @benchmark-expect transaction-order-dependence Faucet.drip pool
// TOD: whether drip pays depends on what earlier drips left in the pool
pragma solidity ^0.5.0;

contract Faucet {
    uint256 pool;

    constructor() public {
        pool = 100;
    }

    function drip() public {
        uint256 amount = 0;
        while (true) {
            amount += 1;
            if (pool > amount && amount > 3) {
                msg.sender.call.value(amount)("");
                pool -= amount;
                break;
            }
        }
    }
}
