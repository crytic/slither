// crytic/slither#1807: only a stored trusted address can call settle(), so nobody else can reenter it
// @benchmark-solc 0.8.28
// @benchmark-class guard
// @benchmark-expect none
pragma solidity 0.8.28;

interface IToken {
    function approve(address spender, uint256 amount) external returns (bool);
}

contract Settlement {
    address public otherContract;
    IToken public token;
    uint256 settled;

    modifier onlyOtherContract() {
        require(msg.sender == otherContract, "Only otherContract can call this");
        _;
    }

    function settle(address spender, uint256 amount) external onlyOtherContract {
        uint256 count = settled;
        token.approve(spender, amount);
        settled = count + 1;
    }
}
