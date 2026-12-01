pragma solidity ^0.8.0;

interface ITarget {
    function g() external returns (uint256);
}

contract TryCatchReentrancy {
    mapping(address => uint256) balances;

    // Not reentrant: the write happens only when the call reverted,
    // which also reverted every reentrant call made during it
    function writeInCatch(ITarget target) external {
        if (balances[msg.sender] == 0) return;
        try target.g() returns (uint256) {
        } catch {
            balances[msg.sender] = 0;
        }
    }

    // Reentrant: the write happens after the call succeeded
    function writeInSuccess(ITarget target) external {
        if (balances[msg.sender] == 0) return;
        try target.g() returns (uint256) {
            balances[msg.sender] = 0;
        } catch {
        }
    }

    // Reentrant: the write happens after the try statement
    function writeAfterTry(ITarget target) external {
        if (balances[msg.sender] == 0) return;
        try target.g() returns (uint256) {
        } catch {
        }
        balances[msg.sender] = 0;
    }

    // Reentrant: the call in the arguments of the try call is not reverted
    function writeInCatchAfterArgumentCall(ITarget target, ITarget other) external {
        if (balances[msg.sender] == 0) return;
        try target.g{gas: other.g()}() returns (uint256) {
        } catch {
            balances[msg.sender] = 0;
        }
    }

    // Reentrant: the outer try call succeeded before the inner one failed
    function writeInNestedCatch(ITarget target) external {
        if (balances[msg.sender] == 0) return;
        try target.g() returns (uint256) {
            try target.g() returns (uint256) {
            } catch {
                balances[msg.sender] = 0;
            }
        } catch {
        }
    }

    function deposit() external payable {
        balances[msg.sender] += msg.value;
    }
}
