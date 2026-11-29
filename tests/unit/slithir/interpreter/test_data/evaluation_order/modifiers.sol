// A placeholder `_` run several times (solc >= 0.4.24): the legacy code generator keeps one
// copy of the parameters and return variables, via-IR passes the original parameters and zeroed
// return variables to each run (docs: ir-breaking-changes, "Function modifiers"). More
// precisely, via-IR passes each run of a modifier's `_` the parameters and return variables as
// they were after the modifier's arguments were evaluated, which may assign them.
contract Modifiers {
    bool active = true;
    uint public runs;

    modifier twice() {
        _;
        _;
    }

    modifier flip() {
        _;
        active = false;
        _;
        active = true;
    }

    modifier loop(uint n) {
        for (uint i = 0; i < n; i++) {
            _;
        }
    }

    modifier pass(uint v) {
        _;
    }

    modifier never() {
        if (runs > 1000) {
            _;
        }
    }

    function incremented(uint a) public twice returns (uint r) {
        r = a++;
    }

    function keptReturn() public flip returns (uint ret) {
        if (active) ret = 1;
    }

    function accumulated(uint a) public loop(3) returns (uint r) {
        runs += 1;
        r += a;
        a += 1;
    }

    function earlyReturn(uint a) public twice returns (uint r) {
        runs += 1;
        if (a > runs) return a;
        r = 7;
    }

    function nested(uint a) public twice loop(2) returns (uint r) {
        r += a;
        a = a * 2;
    }

    function skipped(uint a) public never returns (uint r) {
        r = a;
    }

    function noReturnValue(uint a) public twice {
        runs = runs * 10 + a;
        a = a + 1;
    }

    // legacy 12, via-IR 12: an argument assigns a return variable the body sees
    function argumentAssigns() public pass(x = 2) returns (uint x) {
        x = x + 10;
    }

    // legacy 110, via-IR 10
    function argumentAssignsTwice() public twice pass(x = x + 1) returns (uint x) {
        x = x * 10;
    }

    // legacy 7, via-IR 6
    function argumentAssignsParameter(uint p) public twice pass(p = p + 1) returns (uint x) {
        x = p;
    }
}
