// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// A string literal salt was not converted to bytes32 (solc semantic test
// saltedCreate/salted_create_with_value.sol)
contract B {
    uint256 public x;

    constructor(uint256 a) payable {
        x = a;
    }
}

contract SaltedCreation {
    function create(uint256 a) external payable returns (address, uint256) {
        B b = new B{salt: "abc", value: msg.value}(a);
        return (address(b), b.x());
    }
}
