// crytic/slither#1566 through SafeERC20: the low-level call with data encoding transferFrom
// is the transfer, so the balance read before it is stale when a nested deposit grows it
pragma solidity 0.8.28;

interface IERC20 {
    function balanceOf(address account) external view returns (uint256);
    function transfer(address to, uint256 amount) external returns (bool);
    function transferFrom(address from, address to, uint256 amount) external returns (bool);
}

// OpenZeppelin 4.x: Address.functionCall of abi.encodeWithSelector
library Address {
    function functionCall(address target, bytes memory data) internal returns (bytes memory) {
        return functionCallWithValue(target, data, 0);
    }

    function functionCallWithValue(address target, bytes memory data, uint256 value)
        internal
        returns (bytes memory)
    {
        (bool success, bytes memory returndata) = target.call{value: value}(data);
        require(success, "call failed");
        return returndata;
    }
}

library SafeERC20 {
    using Address for address;

    function safeTransferFrom(IERC20 token, address from, address to, uint256 value) internal {
        _callOptionalReturn(
            token, abi.encodeWithSelector(token.transferFrom.selector, from, to, value)
        );
    }

    // OpenZeppelin 5.0
    function safeTransfer(IERC20 token, address to, uint256 value) internal {
        _callOptionalReturn(token, abi.encodeCall(token.transfer, (to, value)));
    }

    function _callOptionalReturn(IERC20 token, bytes memory data) private {
        bytes memory returndata = address(token).functionCall(data);
        require(returndata.length == 0 || abi.decode(returndata, (bool)), "failed");
    }
}

contract SafeVault {
    using SafeERC20 for IERC20;

    IERC20 token;
    mapping(address => uint256) credit;

    constructor(IERC20 asset) {
        token = asset;
    }

    function deposit(uint256 amount) external {
        uint256 start = token.balanceOf(address(this));
        token.safeTransferFrom(msg.sender, address(this), amount);
        credit[msg.sender] += token.balanceOf(address(this)) - start;
    }

    function withdraw(uint256 amount) external {
        credit[msg.sender] -= amount;
        token.safeTransfer(msg.sender, amount);
    }
}

// The same call data built by its signature
contract SignatureVault {
    IERC20 token;
    mapping(address => uint256) credit;

    constructor(IERC20 asset) {
        token = asset;
    }

    function deposit(uint256 amount) external {
        uint256 start = token.balanceOf(address(this));
        (bool ok, ) = address(token).call(
            abi.encodeWithSignature(
                "transferFrom(address,address,uint256)", msg.sender, address(this), amount
            )
        );
        require(ok);
        credit[msg.sender] += token.balanceOf(address(this)) - start;
    }
}

// solady's SafeTransferLib builds the call data with mstore and calls from assembly. An
// assembly call is not an external call to the reentrancy analysis: not reported
library SafeTransferLib {
    function safeTransferFrom(address token, address from, address to, uint256 amount)
        internal
    {
        assembly {
            let m := mload(0x40)
            mstore(0x60, amount)
            mstore(0x40, to)
            mstore(0x2c, shl(96, from))
            mstore(0x0c, 0x23b872dd000000000000000000000000)
            if iszero(call(gas(), token, 0, 0x1c, 0x64, 0x00, 0x20)) { revert(0, 0) }
            mstore(0x60, 0)
            mstore(0x40, m)
        }
    }
}

contract SoladyVault {
    using SafeTransferLib for address;

    IERC20 token;
    mapping(address => uint256) credit;

    constructor(IERC20 asset) {
        token = asset;
    }

    function deposit(uint256 amount) external {
        uint256 start = token.balanceOf(address(this));
        address(token).safeTransferFrom(msg.sender, address(this), amount);
        credit[msg.sender] += token.balanceOf(address(this)) - start;
    }
}
