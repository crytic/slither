// A local variable is visible from the end of its declaration statement, in its block (>= 0.5)
contract C {
    uint x;
    function f() public returns (uint) {
        uint r = x;
        { uint x = 1; r += x; }
        uint x = x + 1;
        for (uint i = 0; i < 2; i++) { uint y = i; r += y; }
        for (uint i = 0; i < 2; i++) { r += i; }
        r += x;
        try this.g() returns (uint x) { r += x; } catch Error(string memory x) { r += bytes(x).length; }
        return r;
    }
    function g() external pure returns (uint) { return 1; }
}
