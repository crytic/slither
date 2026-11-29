// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// xfail: interpreter: inline assembly is not interpreted
// `x.offset` of a storage pointer and `fp.address` / `fp.selector` of an external function variable
// were unresolved references in inline assembly (solc semantic tests
// inlineAssembly/inline_assembly_storage_access_local_var.sol and
// external_function_pointer_address.sol); they are bound through solc's externalReferences now
contract YulMemberSuffixes {
    uint256[] a;

    function offsetOf() external view returns (uint256 slot, uint256 offset) {
        uint256[] storage x = a;
        assembly {
            slot := x.slot
            offset := x.offset
        }
    }

    function parts() external view returns (address addr, bytes4 sel) {
        function() external fp = this.parts2;
        assembly {
            addr := fp.address
            sel := fp.selector
        }
    }

    function parts2() external {}
}
