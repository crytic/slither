// Read-only reentrancy past a mutex (the Curve pattern): the state-changing functions are
// locked, but a view a third party reads during the call returns the pending state. A view
// that checks the lock and reverts while it is held observes nothing: OpenZeppelin's
// _reentrancyGuardEntered(), Solady's guard slot, a transient lock. The *Open views do not
pragma solidity 0.8.28;

abstract contract ReentrancyGuard {
    uint256 private constant NOT_ENTERED = 1;
    uint256 private constant ENTERED = 2;
    uint256 private _status = NOT_ENTERED;

    modifier nonReentrant() {
        require(_status != ENTERED);
        _status = ENTERED;
        _;
        _status = NOT_ENTERED;
    }

    function _reentrancyGuardEntered() internal view returns (bool) {
        return _status == ENTERED;
    }
}

contract OzPool is ReentrancyGuard {
    uint256 reserve;
    uint256 supply;

    function price() external view returns (uint256) {
        if (_reentrancyGuardEntered()) revert();
        return reserve / supply;
    }

    function priceOpen() external view returns (uint256) {
        return reserve / supply;
    }

    function withdraw(uint256 amount) external nonReentrant {
        uint256 current = reserve;
        supply -= amount;
        (bool ok, ) = msg.sender.call{value: amount}("");
        require(ok);
        reserve = current - amount;
    }
}

contract SoladyPool {
    uint256 private constant _GUARD_SLOT = 0x929eee149b4bd21268;
    uint256 reserve;
    uint256 supply;

    modifier nonReentrant() {
        assembly {
            if eq(sload(_GUARD_SLOT), address()) { revert(0, 0) }
            sstore(_GUARD_SLOT, address())
        }
        _;
        assembly {
            sstore(_GUARD_SLOT, codesize())
        }
    }

    function price() external view returns (uint256) {
        assembly {
            if eq(sload(_GUARD_SLOT), address()) { revert(0, 0) }
        }
        return reserve / supply;
    }

    function priceOpen() external view returns (uint256) {
        return reserve / supply;
    }

    function withdraw(uint256 amount) external nonReentrant {
        uint256 current = reserve;
        supply -= amount;
        (bool ok, ) = msg.sender.call{value: amount}("");
        require(ok);
        reserve = current - amount;
    }
}

contract TransientPool {
    bool transient locked;
    uint256 reserve;
    uint256 supply;

    modifier lock() {
        require(!locked);
        locked = true;
        _;
        locked = false;
    }

    function price() external view returns (uint256) {
        require(!locked);
        return reserve / supply;
    }

    function priceOpen() external view returns (uint256) {
        return reserve / supply;
    }

    function withdraw(uint256 amount) external lock {
        uint256 current = reserve;
        supply -= amount;
        (bool ok, ) = msg.sender.call{value: amount}("");
        require(ok);
        reserve = current - amount;
    }
}
