//@ solc: 0.8.19
// A.f calls B.g, which calls A.f back: the remote summaries used to recurse forever,
// each one in a new engine that did not see the summaries already being computed.

contract B {
    A a;
    uint256 y;
    function g() external { y = 1; a.f(); }
}

contract A {
    B b;
    uint256 x;
    function f() external { x = 1; b.g(); x = 2; } //~ benign: A.x
    function setB(B nb) external { b = nb; }
}
