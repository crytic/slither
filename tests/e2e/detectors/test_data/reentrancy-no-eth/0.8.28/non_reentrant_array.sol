// #1800: `@custom:security non-reentrant` on an array of tokens covers calls to its
// elements, as it covers calls to an annotated variable itself
pragma solidity 0.8.28;

interface IToken {
    function mint(address to, uint256 amount) external;
}

contract Pair {
    /// @custom:security non-reentrant
    IToken[2] tokens;
    IToken[2] untrusted;
    mapping(address => uint256) debt;

    function setTokens(IToken[2] calldata t, IToken[2] calldata u) external {
        tokens = t;
        untrusted = u;
    }

    function borrow(uint8 kind, uint256 amount) external {
        require(debt[msg.sender] == 0);
        tokens[kind].mint(msg.sender, amount);
        debt[msg.sender] = amount;
    }

    function borrowUntrusted(uint8 kind, uint256 amount) external {
        require(debt[msg.sender] == 0);
        untrusted[kind].mint(msg.sender, amount);
        debt[msg.sender] = amount;
    }
}
