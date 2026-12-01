// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// The getter of a public state variable that overrides a base function answers its selector
// (solc semantic test variables/public_state_overridding.sol)
contract Base {
    function value() external virtual returns (uint256) {
        return 5;
    }

    function at(uint256 key) external virtual returns (uint256) {
        return key + 1;
    }
}

contract PublicVariableOverridesFunction is Base {
    uint256 public override value;
    mapping(uint256 => uint256) public override at;

    function set(uint8 v) external {
        value = v;
        at[v] = 9;
    }
}
