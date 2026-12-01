pragma solidity 0.8.0;

interface IToken {
    function transfer(address to, uint256 amount) external returns (bool);
}

library Math {
    function add(uint256 a, uint256 b) internal pure returns (uint256) {
        return a + b;
    }
}

library Pay {
    function send(IToken token, address to) internal {
        token.transfer(to, 1);
    }

    function sendPublic(IToken token, address to) public {
        token.transfer(to, 1);
    }
}

contract LibraryCalls {
    uint256 counter;
    IToken token;

    function inlined() external {
        counter = Math.add(counter, 1);
    }

    function inlinedCall() external {
        Pay.send(token, msg.sender);
    }

    function delegated() external {
        Pay.sendPublic(token, msg.sender);
    }
}
