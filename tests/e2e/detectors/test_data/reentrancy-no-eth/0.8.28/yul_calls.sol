// Calls made from inline assembly are external calls: call and callcode (sending ether unless
// the value is zero) and delegatecall can reenter, staticcall cannot change state
pragma solidity 0.8.28;

interface IERC20 {
    function balanceOf(address account) external view returns (uint256);
    function transferFrom(address from, address to, uint256 amount) external returns (bool);
}

// solady's SafeTransferLib.safeTransferETH: the ether is sent from assembly
library SafeTransferLib {
    function safeTransferETH(address to, uint256 amount) internal {
        assembly {
            if iszero(call(gas(), to, amount, codesize(), 0x00, codesize(), 0x00)) {
                revert(0, 0)
            }
        }
    }
}

contract AssemblyVault {
    using SafeTransferLib for address;

    mapping(address => uint256) balances;

    function deposit() external payable {
        balances[msg.sender] += msg.value;
    }

    // Reentrant: the balance is cleared after the assembly call
    function withdraw() external {
        uint256 amount = balances[msg.sender];
        msg.sender.safeTransferETH(amount);
        balances[msg.sender] = 0;
    }

    // Reentrant without ether: a call with value 0
    function poke(address target) external {
        uint256 amount = balances[msg.sender];
        assembly {
            pop(call(gas(), target, 0, 0, 0, 0, 0))
        }
        balances[msg.sender] = amount + 1;
    }

    // A staticcall cannot change state: not reported
    function peek(address target) external {
        uint256 amount = balances[msg.sender];
        assembly {
            pop(staticcall(gas(), target, 0, 0, 0, 0))
        }
        balances[msg.sender] = amount + 1;
    }

    // A delegatecall runs its target's code here: reentrant
    function delegate(address target) external {
        uint256 amount = balances[msg.sender];
        assembly {
            pop(delegatecall(gas(), target, 0, 0, 0, 0))
        }
        balances[msg.sender] = amount + 1;
    }
}

// OpenZeppelin 5.1's SafeERC20: the call data is abi.encodeCall(transferFrom), sent from assembly
library SafeERC20 {
    function safeTransferFrom(IERC20 token, address from, address to, uint256 value) internal {
        _callOptionalReturn(token, abi.encodeCall(token.transferFrom, (from, to, value)));
    }

    function _callOptionalReturn(IERC20 token, bytes memory data) private {
        uint256 returnSize;
        uint256 returnValue;
        assembly ("memory-safe") {
            let success := call(gas(), token, 0, add(data, 0x20), mload(data), 0, 0x20)
            if iszero(success) {
                revert(0, 0)
            }
            returnSize := returndatasize()
            returnValue := mload(0)
        }
        if (returnSize == 0 ? address(token).code.length == 0 : returnValue != 1) {
            revert();
        }
    }
}

// solady's SafeTransferLib builds the call data with mstore: the call can reenter, but the
// transfer it encodes is not decoded (no token balances are written)
library SafeTransferLib2 {
    function safeTransferFrom(address token, address from, address to, uint256 amount) internal {
        assembly {
            let m := mload(0x40)
            mstore(0x60, amount)
            mstore(0x40, to)
            mstore(0x2c, shl(96, from))
            mstore(0x0c, 0x23b872dd000000000000000000000000)
            if iszero(call(gas(), token, 0, 0x1c, 0x64, 0x00, 0x20)) {
                revert(0, 0)
            }
            mstore(0x60, 0)
            mstore(0x40, m)
        }
    }
}

// crytic/slither#1566 through assembly transfers
contract AssemblyTokenVault {
    using SafeERC20 for IERC20;

    mapping(address => uint256) credit;

    // Reported: the balance read before the transfer is stale after it
    function deposit(IERC20 token, uint256 amount) external {
        uint256 start = token.balanceOf(address(this));
        token.safeTransferFrom(msg.sender, address(this), amount);
        credit[msg.sender] += token.balanceOf(address(this)) - start;
    }

}

// Benign only: the mstore-encoded transfer writes no balance, so no reentrant deposit is seen
// to change the balance read before the call
contract SoladyTokenVault {
    using SafeTransferLib2 for address;

    mapping(address => uint256) credit;

    function depositSolady(IERC20 token, uint256 amount) external {
        uint256 start = token.balanceOf(address(this));
        address(token).safeTransferFrom(msg.sender, address(this), amount);
        credit[msg.sender] += token.balanceOf(address(this)) - start;
    }
}
