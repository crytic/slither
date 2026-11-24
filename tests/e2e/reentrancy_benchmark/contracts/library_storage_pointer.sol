// The library updates a storage struct through a storage pointer after the call
// @benchmark-solc 0.8.28
// @benchmark-class library
// @benchmark-expect reentrancy-no-eth Pool.claim accounts
pragma solidity 0.8.28;

library Accounts {
    struct Account {
        uint256 owed;
        uint256 paid;
    }

    function settle(Account storage account, address payable to) internal {
        uint256 owed = account.owed;
        (bool ok, ) = to.call("");
        require(ok);
        account.paid += owed;
        account.owed = 0;
    }
}

contract Pool {
    using Accounts for Accounts.Account;

    mapping(address => Accounts.Account) accounts;

    function update(address user, uint256 owed) external {
        accounts[user].owed = owed;
    }

    function claim() external {
        accounts[msg.sender].settle(payable(msg.sender));
    }
}
