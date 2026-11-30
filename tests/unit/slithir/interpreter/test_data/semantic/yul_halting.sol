// SPDX-License-Identifier: AGPL-3.0
// Written for Slither in solc's semantic test format: return, revert and stop in inline assembly
// end the whole message call, `leave` only the Yul function, and logs take their data from memory
contract C {
    event E(uint256 indexed a, uint256 b);

    function early() public pure returns (uint256) {
        assembly {
            mstore(0, 42)
            return(0, 32)
        }
    }

    function fails(uint256 x) public pure returns (uint256) {
        assembly {
            if gt(x, 1) {
                mstore(0, x)
                revert(0, 32)
            }
        }
        return x;
    }

    function halt() public pure returns (uint256) {
        assembly {
            stop()
        }
    }

    function leaves(uint256 x) public pure returns (uint256 r) {
        assembly {
            function f(v) -> w {
                w := 1
                if v { leave }
                w := 2
            }
            r := add(f(x), 10)
        }
    }

    function logs(uint256 a, uint256 b) public {
        assembly {
            mstore(0x80, b)
            log2(0x80, 32, 0x8bf8c7bc5d8f7be47fdd785a5e3bb6ed1b34f8fd3d1d4ad8a0f1fb2bca8e1093, a)
        }
    }

    function called() public returns (uint256) {
        return this.early() + 1;
    }
}
// ----
// early() -> 42
// fails(uint256): 1 -> 1
// fails(uint256): 3 -> FAILURE, hex"0000000000000000000000000000000000000000000000000000000000000003"
// halt() ->
// leaves(uint256): 1 -> 11
// leaves(uint256): 0 -> 12
// called() -> 43
