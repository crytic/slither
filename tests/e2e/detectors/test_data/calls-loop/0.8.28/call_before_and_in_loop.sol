pragma solidity 0.8.28;

interface IReceiver {
    function notify() external;
}

contract CallBeforeAndInLoop {
    IReceiver receiver;

    function _notify() internal {
        receiver.notify();
    }

    // The helper is called first outside the loop, then inside it
    function bad(uint256 n) external {
        _notify();
        for (uint256 i = 0; i < n; i++) {
            _notify();
        }
    }

    function good() external {
        _notify();
    }
}
