// test_with_explicit_return
contract WithExplicitReturn {
    function foo(int x) public returns (int y) {
        if(x > 0) {
            return x;
        } else {
            y = x * -1;
        }
    }
}

// test_return_multiple_with_struct
pragma abicoder v2;

struct St {
    uint256 value;
}

contract ReturnMultipleWithStruct {
    function foo(St memory x) public returns (St memory y, uint256 z) {
        z = x.value;
        y = St({value: z + 1});
    }
}

// test_nested_ifs_with_loop_compact
contract NestedIfsWithLoopCompact {
    function foo(uint a) public returns (uint x) {
        x = a;
        if(a == 1) {
            return a;
        } else {
            require(a != 1);
            for (uint i = 0; i < 10; i++) {
                if (x > 10) {
                    if (a < 0) {
                        x = 10 * x;
                    } else {
                        revert();
                    }
                } else {
                    x++;
                }
            }
        }
    }
}

// test_assembly_switch_cases
contract AssemblySwitchCases {
    function foo(uint a) public returns (uint x) {
        assembly {
            switch a
            case 0 { x := 0 }
            case 1 { x := 1 }
            default {
                return(0x0, 32)
            }
        }
    }
}

// test_issue_1846_ternary_in_ternary
contract Issue1846TernaryInTernary {
    function foo(uint x) public returns (uint y) {
        y = x > 0 ? x > 1 ? 2 : 3 : 4;
    }
}
