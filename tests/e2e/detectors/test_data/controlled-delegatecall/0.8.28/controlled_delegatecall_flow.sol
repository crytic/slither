pragma solidity 0.8.28;
contract Proxy {
    function _target(bytes calldata data) internal pure returns (address target) {
        target = abi.decode(data[:32], (address));
    }
    function forward(bytes calldata data) external {
        address target = _target(data);
        (bool ok, ) = target.delegatecall(data[32:]);
        require(ok);
    }
    function forwardMsgData() external {
        address target = abi.decode(msg.data[4:36], (address));
        (bool ok, ) = target.delegatecall("");
        require(ok);
    }
}
