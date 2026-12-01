// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.28;

// Control flow shapes that stress SSA construction, adapted from solc's semanticTests
// (modifiers/, tryCatch/) and from the classic critical-edge cases.

contract Modifiers {
    uint256 public x;
    uint256 public calls;

    // modifiers/break_in_modifier.sol: the placeholder runs in a loop left by break
    modifier run() {
        for (uint256 i = 0; i < 10; i++) {
            _;
            if (i == 1) break;
        }
    }

    // modifiers/function_modifier_multi_with_return.sol: two placeholders, one conditional
    modifier repeat(bool twice) {
        if (twice) _;
        _;
    }

    // modifiers/return_does_not_skip_modifier.sol
    modifier setsx() {
        _;
        x = 9;
    }

    // modifiers/continue_in_modifier.sol
    modifier skipEven(uint256 n) {
        for (uint256 i = 0; i < n; i++) {
            if (i % 2 == 0) continue;
            _;
        }
    }

    function brk() external run {
        uint256 k = x;
        x = k + 1;
    }

    function twice(bool b) external repeat(b) returns (uint256) {
        calls += 1;
        return calls;
    }

    function early() external setsx returns (uint256) {
        return 2;
    }

    function odd(uint256 n) external skipEven(n % 8) {
        x += 3;
    }
}

contract Tries {
    uint256 public last;

    function g(bool b) public pure returns (uint256, uint256) {
        require(b, "failure");
        return (1, 2);
    }

    // tryCatch/nested.sol, with a state write in each clause
    function nested(bool cond1, bool cond2) external returns (uint256 x, uint256 y) {
        last += 1;
        try this.g(cond1) returns (uint256 a, uint256 b) {
            try this.g(cond2) returns (uint256 a2, uint256 b2) {
                (x, y) = (a + a2, b + b2);
            } catch Error(string memory) {
                x = 12;
                last += 100;
            } catch (bytes memory) {
                x = 13;
            }
        } catch Error(string memory) {
            x = 99;
        } catch (bytes memory) {
            x = 98;
        }
        y += last;
    }
}

contract Loops {
    uint256 public total;

    // Nested loops with break and continue in both, and an early return from the inner one
    function grid(uint256 n, uint256 m) external returns (uint256 sum) {
        n %= 6;
        m %= 6;
        for (uint256 i = 0; i < n; i++) {
            if (i == 4) break;
            uint256 j = 0;
            while (true) {
                j++;
                if (j > m) break;
                if ((i + j) % 3 == 0) continue;
                sum += i * j;
                if (sum > 40) return sum + 1000;
            }
            if (i % 2 == 1) continue;
            total += sum;
        }
    }

    // do-while whose continue jumps to the condition
    function countdown(uint256 n) external returns (uint256 r) {
        n %= 20;
        do {
            if (n % 3 == 0) {
                n = n > 0 ? n - 1 : 0;
                continue;
            }
            r += n;
            n = n > 0 ? n - 1 : 0;
        } while (n > 0);
    }

    // Critical edges: the condition jumps straight to the join, and unchecked wraps
    function critical(uint256 a, bool c) external returns (uint256 r) {
        r = a;
        if (c) {
            unchecked {
                r = r - 1 - a;
            }
        }
        if (r > 5) {} else r += total;
        total = r % 1000;
    }
}
