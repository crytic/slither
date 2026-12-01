pragma solidity 0.8.0;
contract C {
    uint256 x = 1;
    bytes32 constant SLOT = keccak256("my.slot");
    function f() external pure returns (bytes32) { return keccak256("something"); }
    function g() external pure returns (uint256) { uint256 a = 3; uint256 b = a * 7; return b; }
}
