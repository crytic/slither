// test_multi_write
contract MultiWrite {
function multi_write(uint val) external pure returns(uint) {
    val = 1;
    val = 2;
    val = 3;
}
}

// test_single_branch_phi
contract SingleBranchPhi {
function single_branch_phi(uint val) external pure returns(uint) {
    if (val == 3) {
        val = 9;
    }
    return val;
}
}

// test_basic_phi
contract BasicPhi {
function basic_phi(uint val) external pure returns(uint) {
    if (val == 3) {
        val = 9;
    } else {
        val = 1;
    }
    return val;
}
}

// test_basic_loop_phi
contract BasicLoopPhi {
function basic_loop_phi(uint val) external pure returns(uint) {
    for (uint i=0;i<128;i++) {
        val = val + 1;
    }
    return val;
}
}

// test_phi_propagation_loop
 contract PhiPropagationLoop {
 function looping(uint v) external pure returns(uint) {
    uint val = 0;
    for (uint i=0;i<v;i++) {
        if (val > i) {
            val = i;
        } else {
            val = 3;
        }
    }
    return val;
}
}

// test_issue_468: Ensure issue 468 is corrected as per
contract Issue468 {
int state = 0;
function f(int a) public returns (int) {
    // phi-node here for state
    if (a < 1) {
        state += 1;
    }
    // phi-node here for state
    return state;
}
}

// test_issue_434
 contract Issue434 {
    int public a;
    function f() public {
        g();
        a += 1;
    }

    function e() public {
        a -= 1;
    }

    function g() public {
        e();
    }
}

// test_issue_473
contract Issue473 {
function f() public returns (int) {
    int a = 1;
    if (a > 0) {
        a = 2;
    }
    if (a == 3) {
        a = 6;
    }
    return a;
}
}

// test_issue_1748
contract Issue1748 {
    uint[] arr;
    function foo(uint i) public {
        arr = [1];
    }
}

// test_issue_1776
contract Issue1776 {
    function foo() public returns (uint) {
        uint[5][10][] memory arr = new uint[5][10][](2);
        return 0;
    }
}

// test_issue_1846_ternary_in_if
contract Issue1846TernaryInIf {
    function foo(uint x) public returns (uint y) {
        if (x > 0) {
            y = x > 1 ? 2 : 3;
        } else {
            y = 4;
        }
    }
}

// test_issue_1846_ternary_in_ternary
contract Issue1846TernaryInTernary {
    function foo(uint x) public returns (uint y) {
        y = x > 0 ? x > 1 ? 2 : 3 : 4;
    }
}

// test_issue_2016
contract Issue2016 {
    function test() external {
        int[] memory a = new int[](5);
    }
}

// test_issue_2509_break_merges_at_loop_exit: Values returned after a loop exited by break are merged at the loop exit
contract Issue2509BreakMergesAtLoopExit {
    function a(uint n) public returns (uint, uint) {
        uint s = 0;
        uint p = 0;
        for (uint i; i < n; i++) {
            s += i;
            p *= i;
            if (i == 3) { break; }
        }
        return (s, p);
    }
}

// test_continue_in_nested_loops
contract ContinueInNestedLoops {
    function f() public returns (uint c) {
        for (uint i = 0; i < 10; i++) {
            for (uint k = 0; k < 10; k++) {
                if (k == 2) { continue; }
                c++;
            }
            if (i == 5) { continue; }
            c++;
        }
    }
}

// test_block_arguments_match_phi_view
contract BlockArgumentsMatchPhiView {
    uint s;
    function f(uint n, bool c) public returns (uint r) {
        for (uint i = 0; i < n; i++) {
            if (c) { r += i; s = r; } else { r = s; }
        }
    }
}

// test_state_variable_merged_only_where_it_is_read: s is written in the branch but not read
// after the join, so only t gets a block parameter
contract StateMergedWhereRead {
    uint s;
    uint t;
    function f(bool c) public returns (uint) {
        if (c) { s = 1; t = 1; }
        return t;
    }
}
