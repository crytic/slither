// SAILFISH not TOD: token allowance race without ether
// @benchmark-solc 0.5.17
// @benchmark-class tod
// @benchmark-expect none
pragma solidity ^0.5.0;

contract IOU {
    mapping(address => mapping(address => uint256)) allowed;
    mapping(address => uint256) balances;

    function approve(address spender, uint256 value) public {
        allowed[msg.sender][spender] = value;
    }

    function transferFrom(address from, address to, uint256 value) public {
        require(allowed[from][msg.sender] >= value && balances[from] >= value && value > 0);
        balances[from] -= value;
        balances[to] += value;
        allowed[from][msg.sender] -= value;
    }
}
