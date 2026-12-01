pragma solidity ^0.8.0;

interface ITarget {
    function f() external returns (uint256, bool);
}

contract TryCatchUnusedReturn {
    uint256 public total;

    // Ignores the second return value
    function ignoresOne(ITarget target) external {
        try target.f() returns (uint256 amount, bool ok) {
            total += amount;
        } catch {
        }
    }

    function usesAll(ITarget target) external {
        try target.f() returns (uint256 amount, bool ok) {
            if (ok) {
                total += amount;
            }
        } catch {
        }
    }
}
