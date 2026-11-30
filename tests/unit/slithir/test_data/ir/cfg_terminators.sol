// solc 0.8.19
// crytic/slither#1708: a statement that always reverts ends the path, like return and throw
contract Reverts {
    error E(uint256 a);

    function revertString(uint256 a) external pure returns (bool) {
        if (a < 50) return true;
        revert("a >= 50");
        return false;
    }

    function revertError(uint256 a) external pure returns (bool) {
        if (a < 50) return true;
        revert E(a);
        return false;
    }

    function requireFalse(uint256 a) external pure returns (uint256 r) {
        r = a;
        require(false, "never");
        r = 1;
    }

    function assertFalse(uint256 a) external pure returns (uint256 r) {
        r = a;
        assert(false);
    }

    // require on a condition that is not the literal false keeps the edge
    function requireCondition(uint256 a) external pure returns (uint256) {
        require(a > 1);
        return a;
    }
}

// crytic/slither#583: break and continue jump to their enclosing loop even when unreachable
contract LoopJumps {
    function unreachableContinue(uint256 a) external pure returns (uint256 r) {
        while (true) {
            r = a;
            break;
            continue;
        }
    }

    function unreachableBreak(uint256 a) external pure returns (uint256 r) {
        for (uint256 i; i < a; i++) {
            r += i;
            continue;
            break;
        }
    }

    function nested(uint256 a) external pure returns (uint256 r) {
        do {
            for (uint256 i = 0; ; i++) {
                if (i > a) break;
                r += i;
            }
            a--;
            if (a % 2 == 0) continue;
            r++;
        } while (a > 0);
    }
}
