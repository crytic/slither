pragma solidity 0.8.2;

interface IToken {
    function transferFrom(address, address, uint256) external returns (bool);
}

// crytic/slither#735: a call in a modifier runs where the modifier places it around `_`
contract Placement {
    uint256 public counter;

    modifier callBefore(IToken token) {
        token.transferFrom(msg.sender, address(this), 1);
        _;
    }

    modifier callAfter(IToken token) {
        _;
        token.transferFrom(msg.sender, address(this), 1);
    }

    // The write runs after the call
    function bump(IToken token) external callBefore(token) {
        counter += 1;
    }

    // The write runs before the call
    function bump2(IToken token) external callAfter(token) {
        counter += 1;
    }
}
