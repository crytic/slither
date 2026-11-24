// SAILFISH cross-function malicious: reentering credit() first re-enables cashOut(), whose guard on ether[msg.sender] was cleared before the call
// @benchmark-solc 0.4.24
// @benchmark-class cross-function
// @benchmark-expect reentrancy-eth Exchange.cashOut tokens
pragma solidity ^0.4.24;

contract Exchange {
    mapping(address => uint256) tokens;
    mapping(address => uint256) ether_;
    mapping(address => bool) used;
    uint256 rate;

    function sellOnce(uint256 amount) public payable {
        if (tokens[msg.sender] >= amount && !used[msg.sender] && amount >= 2) {
            uint256 value = amount / rate;
            tokens[msg.sender] -= value;
            used[msg.sender] = true;
            msg.sender.transfer(value);
        }
    }

    function cashOut() public {
        uint256 e = ether_[msg.sender];
        uint256 t = tokens[msg.sender];
        if (e > 0 && t > 0) {
            uint256 total = e + t * rate;
            used[msg.sender] = true;
            ether_[msg.sender] = 0;
            msg.sender.call.value(total)("");
            tokens[msg.sender] = 0;
        }
    }

    function credit(uint256 amount) public payable {
        ether_[msg.sender] += amount;
    }
}
