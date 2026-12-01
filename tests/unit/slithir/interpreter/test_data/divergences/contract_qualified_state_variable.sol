// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// A write to `C.x`, a state variable named through its contract, was a write through a
// reference pointing to the contract, which crashed the SSA construction (solc semantic tests
// immutable/multiple_initializations.sol and
// inheritance/base_access_to_function_type_variables.sol)
contract Base {
    uint256 public x;
}

contract ContractQualifiedStateVariable is Base {
    uint256 public y;

    function set(uint256 v) external returns (uint256) {
        Base.x += v;
        ContractQualifiedStateVariable.y = Base.x * 2;
        return ContractQualifiedStateVariable.y + x;
    }
}
