// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// solc checks a calldata item where it is accessed, even when its value is not used: the
// offset and length of a dynamic item, the value of a value type (solc semantic tests
// revertStrings/calldata_tail_short.sol, revertStrings/enum_v2.sol and
// abicoder/validation/external_function_type_inside_struct_v2.sol)
contract CalldataAccessChecks {
    enum E { X, Y }

    struct S {
        function() external callback;
    }

    function nested(uint256[][] calldata x) external pure {
        x[0];
    }

    function enums(E[] calldata e) external pure {
        e[1];
    }

    function member(S calldata s) external pure {
        s.callback;
    }

    function probe(uint8 which, uint8 word) external returns (bool ok) {
        bytes memory data;
        if (which % 3 == 0) {
            // x[0] has 2 items, of which only one is in the calldata
            data = abi.encodePacked(this.nested.selector, uint256(0x20), uint256(1), uint256(0x20));
            data = abi.encodePacked(data, uint256(word % 3), uint256(0x42));
        } else if (which % 3 == 1) {
            data = abi.encodePacked(this.enums.selector, uint256(0x20), uint256(2), uint256(0));
            data = abi.encodePacked(data, uint256(word % 3));
        } else {
            // The 24 bytes of the function, then dirty padding when word is odd
            data = abi.encodePacked(this.member.selector, bytes24(0), bytes8(uint64(word % 2)));
        }
        (ok, ) = address(this).call(data);
    }
}
