// SAILFISH owner-only targets (benchmark contracts Disbursement, CobinhoodBuyer): before
// solc 0.5 a constant function is called with CALL, but an address only the owner (or the
// constructor) sets runs no attacker code; anyone sets the target of Open.claim()
pragma solidity 0.4.24;

contract Token {
    uint256 public totalSupply;

    function balanceOf(address who) public constant returns (uint256);
}

contract Owned {
    address owner;
    Token token;
    uint256 withdrawn;

    constructor() public {
        owner = msg.sender;
    }

    function setToken(Token t) public {
        require(msg.sender == owner);
        token = t;
    }

    function claim(uint256 amount) public {
        uint256 used = withdrawn;
        uint256 limit = token.balanceOf(this) + token.totalSupply();
        require(used + amount <= limit);
        withdrawn = used + amount;
    }
}

contract Open {
    Token token;
    uint256 withdrawn;

    function setToken(Token t) public {
        token = t;
    }

    function claim(uint256 amount) public {
        uint256 used = withdrawn;
        uint256 limit = token.balanceOf(this);
        require(used + amount <= limit);
        withdrawn = used + amount;
    }
}
