// Solady ReentrancyGuard: the lock is a raw storage slot set to address(this) in assembly
// @benchmark-solc 0.8.28
// @benchmark-class guard
// @benchmark-expect none
pragma solidity 0.8.28;

abstract contract ReentrancyGuard {
    uint256 private constant _REENTRANCY_GUARD_SLOT = 0x929eee149b4bd21268;

    modifier nonReentrant() {
        assembly {
            if eq(sload(_REENTRANCY_GUARD_SLOT), address()) {
                mstore(0x00, 0xab143c06)
                revert(0x1c, 0x04)
            }
            sstore(_REENTRANCY_GUARD_SLOT, address())
        }
        _;
        assembly {
            sstore(_REENTRANCY_GUARD_SLOT, codesize())
        }
    }
}

contract Vault is ReentrancyGuard {
    mapping(address => uint256) balances;

    function deposit() external payable nonReentrant {
        balances[msg.sender] += msg.value;
    }

    function withdraw(uint256 amount) external nonReentrant {
        uint256 balance = balances[msg.sender];
        require(balance >= amount);
        (bool ok, ) = msg.sender.call{value: amount}("");
        require(ok);
        balances[msg.sender] = balance - amount;
    }

    function withdrawAll() external nonReentrant {
        uint256 balance = balances[msg.sender];
        (bool ok, ) = msg.sender.call{value: balance}("");
        require(ok);
        balances[msg.sender] = 0;
    }
}
