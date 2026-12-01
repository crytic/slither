// SAILFISH reentrancy false positive (BsktToken.create): `require(supply + n > supply)` only
// checks that the later addition cannot overflow; a reentrant redeem() subtracting from the
// supply commutes with the addition. Copy.create() writes back a copy read before the call
pragma solidity 0.8.28;

interface IToken {
    function transferFrom(address from, address to, uint256 amount) external returns (bool);
    function transfer(address to, uint256 amount) external returns (bool);
}

contract Basket {
    uint256 supply;
    mapping(address => uint256) balances;
    IToken token;

    function create(uint256 n) external {
        require(supply + n > supply);
        require(token.transferFrom(msg.sender, address(this), n));
        supply = supply + n;
        balances[msg.sender] = balances[msg.sender] + n;
    }

    function redeem(uint256 n) external {
        require(n <= supply);
        supply = supply - n;
        balances[msg.sender] = balances[msg.sender] - n;
        require(token.transfer(msg.sender, n));
    }
}

contract Copy {
    uint256 supply;
    IToken token;

    function create(uint256 n) external {
        uint256 current = supply;
        require(token.transferFrom(msg.sender, address(this), n));
        supply = current + n;
    }

    function redeem(uint256 n) external {
        supply = supply - n;
        require(token.transfer(msg.sender, n));
    }
}
