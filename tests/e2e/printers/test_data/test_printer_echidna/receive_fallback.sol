pragma solidity ^0.8.0;

contract ReceiveFallback {
    uint256 public deposits;

    function deposit() external payable {
        deposits += msg.value;
    }

    receive() external payable {
        deposits += 1;
    }

    fallback() external payable {
        deposits += 2;
    }
}
