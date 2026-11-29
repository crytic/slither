// test_free_function_properties
 function free_looping(uint v) returns(uint) {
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

contract FreeFunctionProperties {}

// test_ssa_inter_transactional
contract SsaInterTransactional {
    uint my_var_A;
    uint my_var_B;

    function direct_set(uint i) public {
        my_var_A = i;
    }

    function direct_set_plus_one(uint i) public {
        my_var_A = i + 1;
    }

    function indirect_set() public {
        my_var_B = my_var_A;
    }
}

// test_ssa_phi_callbacks
contract SsaPhiCallbacksA {
    uint my_var_A;
    uint my_var_B;

    function direct_set(uint i) public {
        my_var_A = i;
    }

    function use_a() public {
        // Expect a phi-node here
        my_var_B = my_var_A;
        SsaPhiCallbacksB b = new SsaPhiCallbacksB();
        my_var_A = 3;
        b.do_stuff();
        // Expect a phi-node here
        my_var_B = my_var_A;
    }
}

contract SsaPhiCallbacksB {
    function do_stuff() public returns (uint) {
        // This could be calling back into SsaPhiCallbacksA
    }
}

// test_initial_version_exists_for_state_variables_function_assign: In solidity you can write statements such as
contract InitialVersionExistsForStateVariablesFunctionAssign {
    uint a = f();

    function f() internal returns(uint) {
        return a;
    }
}

// test_multiple_named_args_returns: Verifies that named arguments and return values have correct versions
contract MultipleNamedArgsReturns {
    function multi(uint arg1, uint arg2) internal returns (uint ret1, uint ret2) {
        arg1 = arg1 + 1;
        arg2 = arg2 + 2;
        ret1 = arg1 + 3;
        ret2 = arg2 + 4;
    }
}

// test_issue_2210
contract Issue2210 {
function f (int x) public returns(int) {
    int h = 1;
    int k = 5;
    int[5] memory arr = [x, Issue2210.x, Issue2210.y, h - k, h + k];
}
int x= 4;
int y = 5;
}

// test_issue_2210
contract Issue2210_ {
    function _toInts(uint256[] memory a) private pure returns (int256[] memory casted) {
        /// @solidity memory-safe-assembly
        assembly {
            casted := a
        }
    }
}

// test_issue_1683_parameter_without_internal_caller: A parameter only set by external callers is used as its initial version
contract Issue1683ParameterWithoutInternalCaller {
    function f(int a, int b) public returns (int) {
        return a + b;
    }
}

// test_public_parameter_merges_external_and_internal_callers
contract PublicParameterMergesExternalAndInternalCallers {
    function f(uint a) public returns (uint) {
        return a;
    }
    function g(uint x) external returns (uint) {
        return f(x);
    }
}

// test_state_read_after_internal_call_is_defined: A state variable read after a call to a function not writing it keeps a defined version
contract StateReadAfterInternalCallIsDefined {
    uint[1] x;
    function f() public returns (uint) {
        g(x);
        return x[0];
    }
    function g(uint[1] memory arr) public {
        arr[0] = 2;
    }
}

// test_constructor_variables_have_ssa
contract ConstructorVariablesHaveSsa {
    uint a = f();
    function f() internal returns (uint) {
        return a;
    }
}

// test_modifier_placeholder_may_modify_state: State read after the placeholder of a modifier sees the writes of the modified function
contract ModifierPlaceholderMayModifyState {
    uint counter;
    modifier track() {
        uint before = counter;
        _;
        require(counter >= before);
    }
    function inc() public track {
        counter += 1;
    }
}

// test_top_level_function_parameter_merges_callers
function square(uint256 val) pure returns (uint256) {
    return val * val;
}
contract TopLevelFunctionParameterMergesCallers {
    function f(uint256 x) external pure returns (uint256) {
        return square(x);
    }
}

// test_calls_do_not_version_constants_nor_immutables: a call can change neither a constant nor,
// outside a constructor, an immutable (the constructor's base constructor call can)
contract ImmutableBase {
    uint immutable i;
    constructor(uint v) { i = v; }
}

contract CallsKeepConstants is ImmutableBase {
    uint constant K = 3;
    uint immutable j;
    uint s;
    constructor() ImmutableBase(4) { j = i + 1; }
    function g() internal { s += 1; }
    function f() public returns (uint) {
        g();
        return K + i + j + s;
    }
}
