// SPDX-License-Identifier: MIT
pragma solidity ^0.8.19;

type Fixed is uint256;

using {add as +} for Fixed global;

function add(Fixed a, Fixed b) pure returns (Fixed) {
    return Fixed.wrap(Fixed.unwrap(a) + Fixed.unwrap(b));
}

struct Account {
    Fixed balance;
}

library AccountLib {
    function credit(Account storage account, Fixed amount) internal {
        account.balance = account.balance + amount;
    }
}

using AccountLib for Account global;

contract Ledger {
    Account treasury;
    Account reserve;

    function deposit(Fixed amount) external { //~ writes: treasury
        treasury.credit(amount);
    }

    function total() external view returns (Fixed) { //~ writes:
        //~| reads: treasury, reserve
        return treasury.balance + reserve.balance;
    }
}
