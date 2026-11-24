// After try/catch, the catch block runs only if the call reverted, so its reentrant effects were undone
// @benchmark-solc 0.8.28
// @benchmark-class exceptional-flow
// @benchmark-expect reentrancy-no-eth Keeper.onSuccess runs
pragma solidity 0.8.28;

interface ITarget {
    function work() external;
}

contract Keeper {
    uint256 runs;
    uint256 failures;

    function onSuccess(ITarget target) external {
        uint256 current = runs;
        try target.work() {
            runs = current + 1;
        } catch {
        }
    }

    function onFailure(ITarget target) external {
        uint256 current = failures;
        try target.work() {
        } catch {
            failures = current + 1;
        }
    }
}
