// SAILFISH Fig. 14 (delegate-based): run() sets the flag and delegate-calls this contract
// with the caller's data, which can reach notify()'s untrusted callback; a reentrant
// onFallback() passes its check on the pending flag
pragma solidity 0.8.28;

interface IReceiver {
    function onTokens(address from) external;
}

contract Dispatcher {
    bool inFallback;
    uint256 counter;

    function run(bytes memory data) external {
        inFallback = true;
        (bool ok, ) = address(this).delegatecall(data);
        require(ok);
        inFallback = false;
    }

    function onFallback() external {
        require(inFallback);
        counter += 1;
    }

    function notify(address to) external {
        IReceiver(to).onTokens(msg.sender);
    }
}
