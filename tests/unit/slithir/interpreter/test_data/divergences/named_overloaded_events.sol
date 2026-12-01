// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// Named arguments of an overloaded event select the declaration whose parameters have those
// names: `emit Created({newContract: a})` with Created(address) and Created(address,bytes32)
// aborted IR generation (CreateX, crytic/slither#2425)
contract NamedOverloadedEvents {
    event Created(address indexed newContract, bytes32 indexed salt);
    event Created(address indexed newContract);
    event Pair(uint256 a, uint256 b);
    event Pair(uint256 a);

    function one(address a) external {
        emit Created({newContract: a});
    }

    function two(address a, bytes32 s) external {
        emit Created({salt: s, newContract: a});
    }

    function pairs(uint256 x, uint256 y) external {
        emit Pair({b: y, a: x});
        emit Pair({a: y});
    }
}
