// A delegatecall to a user-supplied address can reenter
// @benchmark-solc 0.8.28
// @benchmark-class delegatecall
// @benchmark-expect reentrancy-no-eth Executor.execute nonce
pragma solidity 0.8.28;

contract Executor {
    uint256 public nonce;

    function execute(address target, bytes calldata data) external {
        uint256 current = nonce;
        (bool ok, ) = target.delegatecall(data);
        require(ok);
        nonce = current + 1;
    }
}
