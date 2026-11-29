// Private members of a base are not visible in a derived contract: names reach the file level
uint constant p = 7;
function h() pure returns (uint) { return 3; }
contract A {
    uint private p = 1;
    function h() private pure returns (uint) { return 1; }
    function a() internal view returns (uint) { return p + h(); }
}
contract B is A {
    function g() public pure returns (uint) { return p + h(); }
}
