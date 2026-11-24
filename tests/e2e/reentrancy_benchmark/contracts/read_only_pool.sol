// Read-only reentrancy: every state-changing function is locked, but price() and the reserve getter return a stale reserve during the call
// @benchmark-solc 0.8.28
// @benchmark-class read-only
// @benchmark-expect read-only-reentrancy Pool.withdraw reserve
// @benchmark-expect transaction-order-dependence Pool.withdraw reserve
// @benchmark-expect transaction-order-dependence Pool.withdraw totalShares
// TOD: what a share withdraws depends on the reserve and share supply other users' withdrawals change
pragma solidity 0.8.28;

contract Pool {
    uint256 public totalShares;
    uint256 public reserve;
    mapping(address => uint256) shares;
    bool locked;

    modifier lock() {
        require(!locked);
        locked = true;
        _;
        locked = false;
    }

    function price() external view returns (uint256) {
        return reserve * 1e18 / totalShares;
    }

    function deposit() external payable lock {
        uint256 minted = totalShares == 0 ? msg.value : msg.value * totalShares / reserve;
        shares[msg.sender] += minted;
        totalShares += minted;
        reserve += msg.value;
    }

    function withdraw(uint256 amount) external lock {
        uint256 currentReserve = reserve;
        uint256 value = amount * currentReserve / totalShares;
        shares[msg.sender] -= amount;
        totalShares -= amount;
        (bool ok, ) = msg.sender.call{value: value}("");
        require(ok);
        reserve = currentReserve - value;
    }
}
