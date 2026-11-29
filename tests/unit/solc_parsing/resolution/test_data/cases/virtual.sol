// solc binds a call to the most derived function visible from the contract declaring the body
contract A {
    function _f() internal view virtual returns (uint) { return 1; }
    function get() public view returns (uint) { return _f(); }
    modifier m() virtual { _; }
    function withM() public m {}
}
contract B is A {
    function _f() internal view virtual override returns (uint) { return super._f() + 2; }
    modifier m() virtual override { _; }
}
contract C is A {
    function _f() internal view virtual override returns (uint) { return super._f() + 3; }
}
contract D is B, C {
    function _f() internal view override(B, C) returns (uint) { return super._f(); }
    modifier m() override(A, B) { _; }
    function h() public view m returns (uint) { return _f() + A._f(); }
}
