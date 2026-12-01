pragma solidity 0.8.28;

// Forwards every call: the implementation can send the ether it receives
contract ProxyGood {
    address immutable implementation;

    constructor(address impl) {
        implementation = impl;
    }

    fallback() external payable {
        address impl = implementation;
        assembly {
            calldatacopy(0, 0, calldatasize())
            let ok := delegatecall(gas(), impl, 0, calldatasize(), 0, 0)
            returndatacopy(0, 0, returndatasize())
            if iszero(ok) { revert(0, returndatasize()) }
            return(0, returndatasize())
        }
    }
}

// Deploys a child holding its ether
contract CreateGood {
    receive() external payable {}

    function deploy(bytes memory code) external returns (address child) {
        assembly {
            child := create(selfbalance(), add(code, 0x20), mload(code))
        }
    }
}

contract Create2Good {
    receive() external payable {}

    function deploy(bytes memory code, bytes32 salt) external returns (address child) {
        assembly {
            child := create2(selfbalance(), add(code, 0x20), mload(code), salt)
        }
    }
}

// Deploys without value: the ether stays locked
contract CreateBad {
    receive() external payable {}

    function deploy(bytes memory code) external returns (address child) {
        assembly {
            child := create(0, add(code, 0x20), mload(code))
        }
    }
}

// The offset of the input happens to be a variable: still no value is sent
contract StaticCallBad {
    receive() external payable {}

    function read(address target, uint256 offset) external view returns (bool ok) {
        assembly {
            ok := staticcall(gas(), target, offset, 0, 0, 0)
        }
    }
}
