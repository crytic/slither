// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// A continue jumped to the last statement of a while body when it was an expression (taken for
// the loop expression of a for loop), and to the start of a do-while body when the search for
// the loop header went through the start of the loop
contract ContinueTarget {
    function whileLoop(uint256 n) external pure returns (uint256 r) {
        n %= 20;
        while (n > 0) {
            if (n % 3 == 0) {
                n--;
                continue;
            }
            r += n;
            n--;
        }
    }

    function doWhile(uint256 n) external pure returns (uint256 r) {
        n %= 10;
        do {
            n = n > 0 ? n - 1 : 0;
            if (n % 2 == 0) continue;
            r += n;
        } while (n > 0);
    }

    function forWithoutCondition(uint256 n) external pure returns (uint256 r) {
        n %= 10;
        for (uint256 i = 0; ; i++) {
            if (i >= n) break;
            if (i % 2 == 0) continue;
            r += i;
        }
    }
}
