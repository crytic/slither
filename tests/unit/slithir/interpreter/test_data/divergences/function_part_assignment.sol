// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// `fp.address := a` in assembly writes the version of fp that its SSA weak update defines, not
// the version the update copied (solc semantic test
// inlineAssembly/external_function_pointer_address_assignment.sol)
contract FunctionPartAssignment {
    function target() external {}

    function setAddress(address a) external view returns (address) {
        function() external fp = this.target;
        assembly {
            fp.address := a
        }
        return fp.address;
    }

    function setSelector(uint32 s) external view returns (bytes4) {
        function() external fp = this.target;
        assembly {
            fp.selector := s
        }
        return fp.selector;
    }
}
