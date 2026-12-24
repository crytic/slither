pragma solidity 0.5.16;

library ClockPub {
    function current() public view returns (uint256) {
        return block.timestamp;
    }
}

// Bad: `now` and `block.difficulty` are the pre-0.7 spellings of TIMESTAMP and PREVRANDAO.
contract LegacyAccount {
    function validateUserOp(bytes calldata, bytes32, uint256) external returns (uint256) {
        require(now > 0, "clock");
        return block.difficulty;
    }
}

contract ImplicitAbstractPaymaster {
    function validatePaymasterUserOp(bytes calldata, bytes32, uint256) external
        returns (bytes memory, uint256)
    {
        return (abi.encode(_deadline()), 0);
    }

    function _deadline() internal returns (uint256);
}

contract ConcretePaymaster is ImplicitAbstractPaymaster {
    function _deadline() internal returns (uint256) {
        return now + 1 days;
    }
}

contract PublicLibraryPaymaster {
    function validatePaymasterUserOp(bytes calldata, bytes32, uint256) external view
        returns (bytes memory, uint256)
    {
        return (abi.encode(ClockPub.current()), 0);
    }
}

contract LowLevelDelegateAccount {
    function validateUserOp(bytes calldata, bytes32, uint256) external returns (uint256) {
        address target = address(this);
        target.delegatecall(bytes(""));
        return 0;
    }
}

contract AssemblyDelegatecallAccount {
    function validateUserOp(bytes calldata, bytes32, uint256) external returns (uint256 validationData) {
        address target;
        uint256 my_delegatecall = 1;
        assembly {
            let ok := delegatecall(gas(), target, 0, 0, 0, 0)
            validationData := ok
        }
        my_delegatecall;
    }
}


contract TimestampAsmAccount {
    function validateUserOp(bytes calldata, bytes32, uint256) external returns (uint256 validationData) {
        assembly {
            validationData := timestamp()
        }
    }
}

contract BalanceAsmAccount {
    function validateUserOp(bytes calldata, bytes32, uint256) external returns (uint256 validationData) {
        address addr;
        assembly {
            validationData := balance(addr)
        }
    }
}

contract ModifierDelegateAccount {
    modifier delegateMod() {
        address target;
        target.delegatecall(bytes(""));
        _;
    }

    function validateUserOp(bytes calldata, bytes32, uint256) external delegateMod returns (uint256) {
        return 0;
    }
}

contract AbstractVirtualLegacy {
    function validateUserOp(bytes calldata, bytes32, uint256) external returns (uint256) {
        return _validateSig();
    }

    function _validateSig() internal returns (uint256);
}

contract VirtualTimestampChild is AbstractVirtualLegacy {
    function _validateSig() internal returns (uint256) {
        return now;
    }
}

contract VirtualDelegatecallChild is AbstractVirtualLegacy {
    function _validateSig() internal returns (uint256) {
        address target;
        target.delegatecall(bytes(""));
        return 0;
    }
}

contract ExecuteOnlyDelegate {
    function validateUserOp(bytes calldata, bytes32, uint256) external returns (uint256) {
        return 0;
    }

    function execute(address target) external {
        target.delegatecall(bytes(""));
    }
}