// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// `catch Error(string)` takes revert data that goes on after the string, as long as its
// offset and length stay in the data (solc semantic test tryCatch/malformed_error.sol)
contract CatchErrorTrailingData {
    function fail(uint8 size) external pure {
        assembly {
            mstore(0, 0x08c379a000000000000000000000000000000000000000000000000000000000)
            mstore(4, 0x20)
            mstore(0x24, 7)
            mstore(0x44, "abcdefg")
            revert(0, mul(size, 2))
        }
    }

    function f(uint8 size) external returns (uint256 clause, string memory message) {
        try this.fail(size) {
            clause = 0;
        } catch Error(string memory m) {
            (clause, message) = (1, m);
        } catch Panic(uint256) {
            clause = 2;
        } catch {
            clause = 3;
        }
    }
}
