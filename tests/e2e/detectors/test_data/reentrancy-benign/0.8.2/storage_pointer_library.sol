// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;

interface IToken {
    function transfer(address to, uint256 amount) external returns (bool);
}

library Balances {
    struct Book {
        mapping(address => uint256) amounts;
    }

    function set(Book storage book, address account, uint256 amount) internal {
        book.amounts[account] = amount;
    }

    function get(Book storage book, address account) internal view returns (uint256) {
        return book.amounts[account];
    }
}

contract Vault {
    using Balances for Balances.Book;

    struct Entry {
        uint256 amount;
    }

    IToken public token;
    Balances.Book private book;
    Entry private pending;
    Entry private settled;

    // The write through the library storage parameter happens after the external call
    function withdraw() external {
        uint256 amount = book.get(msg.sender);
        token.transfer(msg.sender, amount);
        book.set(msg.sender, 0);
    }

    function _clear(Entry storage entry) internal {
        entry.amount = 0;
    }

    // Only pending is written after the external call, not settled
    function release() external {
        uint256 amount = pending.amount;
        token.transfer(msg.sender, amount);
        _clear(pending);
    }

    function settle() external {
        _clear(settled);
    }

    function read() external view returns (uint256, uint256) {
        return (pending.amount, settled.amount);
    }
}
