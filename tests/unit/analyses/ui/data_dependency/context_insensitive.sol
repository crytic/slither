//@ slither-option: context_insensitive_data_dependency
// The context-insensitive option merges every caller of a function.

contract Merged {
    uint a;
    uint b;

    function f(uint x) internal returns (uint) { return x; }
    function test1(uint paramA) public { a = f(paramA); }
    function test2(uint paramB) public { b = f(paramB); } //~ depends(contract): a <- paramB
}

contract MergedPointers {
    struct S { uint x; uint y; }
    S st;

    function set(S storage p, uint v) internal { p.x = v; }
    function first(uint fa) public { set(st, fa); } //~ depends(contract): st <- fa
    function second(uint sb) public { set(st, sb); } //~ depends(contract): st <- sb
}
