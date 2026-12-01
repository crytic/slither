// solc 0.6.12
// test_each_base_keeps_its_directive, test_directives_are_inherited_before_0_7: using for
// directives resolve in the contract declaring the function, and are inherited before 0.7.0
pragma solidity >=0.6.0;
library LibA { function ping(uint256 v) internal pure returns (uint256) { return v + 1; } }
library LibB { function pong(uint256 v) internal pure returns (uint256) { return v + 2; } }
abstract contract BaseA {
    using LibA for uint256;
    function a(uint256 v) public pure returns (uint256) { return v.ping(); }
}
abstract contract BaseB {
    using LibB for uint256;
    function b(uint256 v) public pure returns (uint256) { return v.pong(); }
}
contract Derived is BaseA, BaseB {
    function c(uint256 v) public pure returns (uint256) { return v.ping() + v.pong(); }
}
