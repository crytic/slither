pragma solidity 0.8.28;
contract A {
    address payable receiver;
    function setReceiver(address payable r) external { receiver = r; }
    function pay() external { receiver.transfer(address(this).balance); }
    function _pick(address payable to) internal pure returns (address payable) { return to; }
    function payTo(address payable to) external {
        address payable chosen = _pick(to);
        chosen.transfer(address(this).balance);
    }
}
