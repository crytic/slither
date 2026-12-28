pragma solidity ^0.8.0;

contract AssemblyCalls {
    function callWithValue(address to, uint256 amount) external returns (bool ok) {
        assembly {
            ok := call(gas(), to, amount, 0, 0, 0, 0)
        }
    }

    function callWithGas(address to) external {
        assembly {
            let ok := call(5000, to, 0, 0, 0, 0, 0)
            if iszero(ok) { revert(0, 0) }
        }
    }

    function delegate(address impl) external {
        assembly {
            let ok := delegatecall(gas(), impl, 0, calldatasize(), 0, 0)
            if iszero(ok) { revert(0, 0) }
        }
    }

    function staticRead(address to) external view returns (uint256 r) {
        assembly {
            let ok := staticcall(gas(), to, 0, 0, 0, 32)
            if iszero(ok) { revert(0, 0) }
            r := mload(0)
        }
    }

    function ignored(address to) external {
        assembly {
            pop(call(gas(), to, 0, 0, 0, 0, 0))
        }
    }

    function precompile(bytes32 h) external view returns (address signer) {
        assembly {
            mstore(0, h)
            pop(staticcall(gas(), 1, 0, 128, 0, 32))
            signer := mload(0)
        }
    }

    function p256Verify(bytes32 h) external view returns (bool valid) {
        assembly {
            mstore(0, h)
            pop(staticcall(gas(), 0x100, 0, 160, 0, 32))
            valid := mload(0)
        }
    }
}
