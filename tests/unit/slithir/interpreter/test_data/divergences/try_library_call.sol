// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// `try` catches the revert of a public library function, which runs in a DELEGATECALL whose
// changes the revert undoes (solc semantic test tryCatch/try_catch_library_call.sol)
library L {
    struct S {
        uint256 x;
    }

    function check(S storage s, uint256 value) public returns (uint256) {
        s.x = value;
        require(value % 2 == 0, "odd");
        return value + 1;
    }
}

contract TryLibraryCall {
    using L for L.S;

    L.S s;

    function f(uint256 value) external returns (uint256, string memory, uint256) {
        try s.check(value) returns (uint256 r) {
            return (r, "", s.x);
        } catch Error(string memory message) {
            return (0, message, s.x);
        }
    }
}
