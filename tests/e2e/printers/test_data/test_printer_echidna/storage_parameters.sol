pragma solidity 0.8.0;

contract StorageParameters {
    struct Account {
        uint256 balance;
    }

    Account account;

    function _read(Account storage a) internal view returns (uint256) {
        return a.balance;
    }

    function _bump(Account storage a) internal {
        a.balance += 1;
    }

    // Passes storage to a helper that only reads it
    function peek() external returns (uint256) {
        return _read(account);
    }

    // Passes storage to a helper that writes it
    function bump() external {
        _bump(account);
    }
}
