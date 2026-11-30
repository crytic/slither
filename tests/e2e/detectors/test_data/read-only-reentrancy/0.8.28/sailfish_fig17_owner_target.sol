// SAILFISH Fig. 17 (owner-only, SAILFISH false positive): the call target is set only by the
// creator, and balanceOf is a static call that cannot write state
pragma solidity 0.8.28;

interface IToken {
    function balanceOf(address who) external view returns (uint256);
}

contract PreToken {
    address creator;
    IToken backing;
    mapping(address => uint256) balances;

    constructor() {
        creator = msg.sender;
    }

    function setBacking(address token) external {
        require(msg.sender == creator);
        backing = IToken(token);
    }

    function burn(uint256 amount) external {
        require(backing.balanceOf(address(this)) >= amount);
        balances[msg.sender] -= amount;
    }
}
