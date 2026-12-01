pragma solidity ^0.8.0;
library LibA { function ping(uint256 v) internal pure returns (uint256) { return v + 1; } }
library LibB { function pong(uint256 v) internal pure returns (uint256) { return v + 2; } }
abstract contract BaseA {
    using LibA for *;
    function callPing(uint256 v) internal pure returns (uint256) { return v.ping(); }
}
abstract contract BaseB {
    using LibB for *;
    function callPong(uint256 v) internal pure returns (uint256) { return v.pong(); }
}
contract Derived is BaseA, BaseB {
    function go(uint256 v) external pure returns (uint256) { return callPing(v) + callPong(v); }
}
