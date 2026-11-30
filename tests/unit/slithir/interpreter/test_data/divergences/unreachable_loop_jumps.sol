// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// crytic/slither#583: a continue after a break has no predecessor, and the search for its loop
// through the predecessors failed: the function was dropped. crytic/slither#1708: the statements
// after a revert were reachable from it.
contract UnreachableLoopJumps {
    uint256 public total;

    function whileTrue(uint256 a) external returns (uint256 r) {
        while (true) {
            r = a % 7;
            total += r;
            break;
            continue;
        }
    }

    function forLoop(uint256 n) external returns (uint256 r) {
        n %= 10;
        for (uint256 i; i < n; i++) {
            r += i;
            continue;
            break;
        }
        total = r;
    }

    function afterRevert(uint256 a) external returns (uint256) {
        if (a % 3 != 0) return a;
        total += 1;
        revert("multiple of 3");
        total += 2;
        return 0;
    }
}
