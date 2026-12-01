//@ slither-option: context_insensitive_data_dependency
// The context-insensitive option merges every caller of a function.

contract Merged {
    uint a;
    uint b;

    function f(uint x) internal returns (uint) { return x; }
    function test1(uint paramA) public { a = f(paramA); }
    function test2(uint paramB) public { b = f(paramB); } //~ depends(contract): a <- paramB

    // The value reaches b through the block parameter of t at the join
    function join(uint p, bool c) public {
        uint t = 0;
        if (c) { t = p; }
        b = t; //~ depends(contract): b <- p
    }
}

contract MergedPointers {
    struct S { uint x; uint y; }
    S st;

    function set(S storage p, uint v) internal { p.x = v; }
    function first(uint fa) public { set(st, fa); } //~ depends(contract): st <- fa
    function second(uint sb) public { set(st, sb); } //~ depends(contract): st <- sb
}
