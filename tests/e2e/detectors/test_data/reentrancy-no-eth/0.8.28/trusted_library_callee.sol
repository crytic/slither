// The trust of fixed callees follows the address into a library: an immutable token passed to
// SafeERC20 (OpenZeppelin 5.1, which calls from assembly) is trusted by default, and reported
// with reentrancy_untrusted_fixed_callees
pragma solidity 0.8.28;

interface IERC20 {
    function balanceOf(address account) external view returns (uint256);
    function transferFrom(address from, address to, uint256 amount) external returns (bool);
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

contract ImmutableAssetVault {
    using SafeERC20 for IERC20;

    IERC20 immutable asset;
    mapping(address => uint256) credit;

    constructor(IERC20 token) {
        asset = token;
    }

    function deposit(uint256 amount) external {
        uint256 start = asset.balanceOf(address(this));
        asset.safeTransferFrom(msg.sender, address(this), amount);
        credit[msg.sender] += asset.balanceOf(address(this)) - start;
    }
}
