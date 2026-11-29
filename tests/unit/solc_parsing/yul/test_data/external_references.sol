// SPDX-License-Identifier: AGPL-3.0
pragma solidity 0.8.28;

uint256 constant TOP = 7;

contract C {
    uint256[] a;

    function shadowed() external pure returns (uint256 r) {
        uint256 x = 1;
        {
            uint256 x = 2;
            assembly {
                r := x
            }
        }
        r += x;
    }

    function suffixes(uint256[] calldata c) external view returns (uint256 s, uint256 o, uint256 n, uint256 co) {
        uint256[] storage x = a;
        assembly {
            s := x.slot
            o := x.offset
            n := c.length
            co := c.offset
        }
    }

    function pointer() external view returns (address addr, bytes4 sel) {
        function() external fp = this.target;
        assembly {
            addr := fp.address
            sel := fp.selector
        }
    }

    function target() external {}

    function writes(uint256[] calldata c) external view returns (uint256 n) {
        function() external fp = this.target;
        assembly {
            fp.address := 0
            c.length := 1
        }
        n = c.length;
    }

    function builtinNames() external view returns (uint256 r) {
        assembly {
            function basefee() -> v {
                v := TOP
            }
            let prevrandao := sload(0)
            r := add(basefee(), prevrandao)
        }
    }
}
