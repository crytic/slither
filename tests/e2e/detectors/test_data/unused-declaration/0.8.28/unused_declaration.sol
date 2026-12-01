pragma solidity 0.8.28;
error TopUsed();
error TopUnused();
interface I { event IEv(uint256 x); }
library L { event LEv(); error LErr(); }
contract Base {
    event Used(uint256 x);
    event Unused();
    event BySelector();
    error E1();
    error E2();
    error ESel();
    modifier m() { _; }
    modifier unusedMod() { _; }
    modifier virt() virtual { _; }
    function f() external m { emit Used(1); if (msg.sender == address(0)) revert E1(); }
    function g() external pure returns (bytes4, bytes32) { return (ESel.selector, BySelector.selector); }
    function h() external { emit I.IEv(2); revert TopUsed(); }
    function k() external virt { emit L.LEv(); }
}
contract D is Base {
    modifier virt() override { _; }
}
contract Loc {
    function f(uint256 a) external pure returns (uint256 r) {
        uint256 unusedLocal = a + 1;
        uint256 used = a * 2;
        assembly {
            let data := calldataload(4)
            let kept := calldataload(36)
            r := kept
        }
        return used + r;
    }
}
