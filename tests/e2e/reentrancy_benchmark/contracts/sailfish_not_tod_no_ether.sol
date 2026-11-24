// SAILFISH not TOD: first come, first served, without ether
// @benchmark-solc 0.5.17
// @benchmark-class tod
// @benchmark-expect none
pragma solidity ^0.5.0;

contract Registry {
    mapping(uint256 => address) slots;

    function reserve(uint256 id) public {
        if (slots[id] == address(0)) {
            slots[id] = msg.sender;
        }
    }
}
