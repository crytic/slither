pragma solidity 0.8.28;

contract LoopInHelper {
    uint256 total;
    uint256 count;

    // The loop is in the helper: the entry point calls it outside any loop
    function bad() external {
        _accumulate(10);
    }

    function _accumulate(uint256 n) internal {
        for (uint256 i = 0; i < n; i++) {
            total += i;
        }
    }

    // Called before the loop and inside it: the call inside the loop writes in a loop
    function bad2(uint256 n) external {
        _bump();
        for (uint256 i = 0; i < n; i++) {
            _bump();
        }
    }

    function _bump() internal {
        count += 1;
    }

    function good(uint256 n) external {
        uint256 local = total;
        for (uint256 i = 0; i < n; i++) {
            local += i;
        }
        total = local;
    }

    // crytic/slither#1338: the write is followed by a return, it runs once
    function good2(uint256[] memory values) external {
        for (uint256 i = 0; i < values.length; i++) {
            if (values[i] > block.timestamp) {
                total = i;
                return;
            }
        }
    }

    // Followed by a break: runs once too
    function good3(uint256[] memory values) external {
        for (uint256 i = 0; i < values.length; i++) {
            if (values[i] > block.timestamp) {
                total = i;
                break;
            }
        }
    }
}
